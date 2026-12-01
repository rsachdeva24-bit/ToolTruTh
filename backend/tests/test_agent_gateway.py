"""Agent-facing gateway: per-session memory, check_reserve, agent_feedback and the MCP server.
Uses the fake Shopify from test_shopify_live, so no internet or Shopify account is needed."""
import asyncio

import pytest

from gateway.live import LiveShopifyHandler
from gateway.models import AgentObservation
from mcp_server import GatewayClient, build_server
from tests.test_shopify_live import (admin_headers, api, db, item, level,  # noqa: F401  (fixtures)
                                     never_use_real_shopify, shop)


def stock(shop, available, updated="2026-11-01T11:00:00Z"):
    shop.items = [item(levels=[level(456, "A", available=available, updated=updated)])]


# ------------------------------------------------------------------ session memory
def test_gateway_remembers_what_this_session_saw(shop, db):
    h = LiveShopifyHandler(db)
    first = h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="s1")["agent_feedback"]
    assert first["you_saw"] is None and first["now"]["available"] == 10 and first["decision"] == "allow"
    stock(shop, 7)
    second = h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="s1")["agent_feedback"]
    assert second["decision"] == "allow"                       # reading is how an agent refreshes
    assert second["you_saw"]["available"] == 10 and second["now"]["available"] == 7
    assert {"field": "available", "from": 10, "to": 7} in second["changed_since_you_looked"]


def test_sessions_do_not_share_memory(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="s1")
    other = h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="s2")["agent_feedback"]
    assert other["you_saw"] is None


def test_without_session_there_is_no_memory_but_feedback_is_present(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "agent")
    assert out["agent_feedback"]["you_saw"] is None and out["agent_feedback"]["next_step"]
    assert db.query(AgentObservation).count() == 0


def test_failed_lookup_is_not_remembered(shop, db):
    shop.items = []
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "NOPE-1"}, "agent", session_id="s1")
    assert out["agent_feedback"]["decision"] == "block" and "Check the SKU" in out["agent_feedback"]["next_step"]
    assert db.query(AgentObservation).count() == 0


# ------------------------------------------------------------------- check_reserve
def test_reserve_check_passes_when_view_is_current(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="s1")
    fb = h.call("check_reserve", {"sku": "TT-001", "quantity": 4}, "agent", session_id="s1")["agent_feedback"]
    assert fb["decision"] == "allow" and "Safe to reserve 4" in fb["next_step"]


def test_stale_view_requests_more_evidence_then_retry_passes(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="s1")       # agent sees 10
    stock(shop, 5)                                                             # a customer buys 5
    fb = h.call("check_reserve", {"sku": "TT-001", "quantity": 4}, "agent", session_id="s1")["agent_feedback"]
    assert fb["decision"] == "request_more_evidence"
    assert fb["you_saw"]["available"] == 10 and fb["now"]["available"] == 5
    assert "out of date" in fb["next_step"] and "available=5" in fb["next_step"]
    again = h.call("check_reserve", {"sku": "TT-001", "quantity": 4}, "agent", session_id="s1")["agent_feedback"]
    assert again["decision"] == "allow"                                        # the agent now knows 5


def test_not_enough_stock_is_blocked_even_if_view_is_stale(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="s1")
    stock(shop, 5)
    out = h.call("check_reserve", {"sku": "TT-001", "quantity": 8}, "agent", session_id="s1")
    fb = out["agent_feedback"]
    assert fb["decision"] == "block" and "Reserve at most 5" in fb["next_step"]
    assert any(c["name"] == "sufficient_stock" and not c["passed"] for c in out["checks"])


def test_reserve_check_without_prior_look_uses_live_value(shop, db):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 3}, "agent", session_id="new")
    assert out["decision"] == "allow"
    assert any("had not looked" in c["reason"] for c in out["checks"])


@pytest.mark.parametrize("qty", [0, -1, "3", True, 100001, None])
def test_bad_quantity_never_reaches_shopify(shop, db, qty):
    payload = {"sku": "TT-001"} if qty is None else {"sku": "TT-001", "quantity": qty}
    out = LiveShopifyHandler(db).call("check_reserve", payload, "agent", session_id="s1")
    assert out["decision"] == "block" and out["fault_type"] == "schema" and shop.graphql_calls == 0


def test_check_reserve_never_writes(shop, db):
    LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 1}, "agent", session_id="s1")
    assert shop.graphql_calls == 1          # one read, nothing else


# -------------------------------------------------------------------------- route
def test_route_passes_session_and_validates_it(api, shop, admin_headers):
    body = {"domain": "ecommerce", "provider": "shopify", "action": "get_inventory",
            "payload": {"sku": "TT-001"}, "session_id": "web-1"}
    assert api.post("/gateway/call", json=body, headers=admin_headers).json()["agent_feedback"]["you_saw"] is None
    stock(shop, 6)
    fb = api.post("/gateway/call", json=body, headers=admin_headers).json()["agent_feedback"]
    assert fb["you_saw"]["available"] == 10 and fb["now"]["available"] == 6
    assert api.post("/gateway/call", json={**body, "session_id": "x" * 121}, headers=admin_headers).status_code == 400


# ---------------------------------------------------------------------- MCP server
def test_mcp_client_goes_through_the_gateway(api, shop, admin_headers):
    gw = GatewayClient(http=api, username="adm", password="pw-12345678", session_id="mcp-test")
    first = gw.call("get_inventory", {"sku": "TT-001"})
    assert first["decision"] == "allow" and first["evidence_entity"] == "shopify:TT-001:456"
    stock(shop, 2)
    fb = gw.call("check_reserve", {"sku": "TT-001", "quantity": 3})
    assert fb["decision"] == "block" and fb["you_saw"]["available"] == 10 and fb["now"]["available"] == 2


def test_mcp_client_reports_unverified_instead_of_crashing(api, shop):
    gw = GatewayClient(http=api, username="adm", password="wrong", session_id="mcp-test")
    fb = gw.call("get_inventory", {"sku": "TT-001"})
    assert fb["decision"] == "request_more_evidence" and "Do not act" in fb["next_step"]
    assert shop.graphql_calls == 0


def test_mcp_server_exposes_the_two_tools(api, shop, admin_headers):
    server = build_server(GatewayClient(http=api, username="adm", password="pw-12345678", session_id="t"))
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"check_order_transition", "get_stock", "check_reserve", "get_room_inventory", "check_room_booking", "release_room_claim", "demo_room_race", "create_shopify_order", "create_room_booking", "get_creation_status"}


# --------------------------------------------------------------------- budget / price
def priced(shop, price, available=10):
    it = item(levels=[level(456, "A", available=available)])
    it["node"]["variant"]["price"] = price
    shop.items = [it]


def test_order_within_budget_is_allowed(shop, db):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 2, "budget_limit": 2000},
                                      "agent", session_id="b1")
    assert out["decision"] == "allow" and "total of 1998" in out["agent_feedback"]["next_step"]
    assert any(c["name"] == "user_constraints" and c["passed"] for c in out["checks"])


def test_order_over_budget_asks_the_user(shop, db):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 3, "budget_limit": 2000},
                                      "agent", session_id="b1")
    fb = out["agent_feedback"]
    assert fb["decision"] == "request_more_evidence"
    assert "Total 2997 (3 x 999) exceeds the customer's budget of 2000" in fb["why"]
    assert "covers at most 2" in fb["next_step"] and "approval" in fb["next_step"]


def test_budget_uses_the_live_price_not_the_one_the_agent_saw(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="b2")       # agent sees price 999
    priced(shop, "1100.00")                                                   # store raises the price
    out = h.call("check_reserve", {"sku": "TT-001", "quantity": 2, "budget_limit": 2000}, "agent", session_id="b2")
    fb = out["agent_feedback"]
    assert fb["decision"] == "request_more_evidence"
    assert fb["you_saw"]["price"] == 999.0 and fb["now"]["price"] == 1100.0
    assert "Over the customer's budget" in fb["next_step"] and "covers at most 1" in fb["next_step"]
    assert any(c["name"] == "freshness" and "price was 999.0, now 1100.0" in c["reason"] for c in out["checks"])


def test_price_change_alone_makes_the_view_stale(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "agent", session_id="b3")
    priced(shop, "899.00")                                                    # cheaper: still within budget
    fb = h.call("check_reserve", {"sku": "TT-001", "quantity": 1, "budget_limit": 5000},
                "agent", session_id="b3")["agent_feedback"]
    assert fb["decision"] == "request_more_evidence" and "price=899.0" in fb["next_step"]


def test_budget_with_unknown_price_is_not_guessed(shop, db):
    it = item()
    it["node"]["variant"]["price"] = None
    shop.items = [it]
    fb = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 1, "budget_limit": 100},
                                     "agent", session_id="b4")["agent_feedback"]
    assert fb["decision"] == "request_more_evidence" and "price is unknown" in fb["next_step"]


def test_out_of_stock_beats_over_budget(shop, db):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 50, "budget_limit": 10},
                                      "agent", session_id="b5")
    assert out["decision"] == "block"                                         # hard failure wins


@pytest.mark.parametrize("budget", [0, -5, "2000", True])
def test_bad_budget_never_reaches_shopify(shop, db, budget):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 1, "budget_limit": budget},
                                      "agent", session_id="b6")
    assert out["fault_type"] == "schema" and shop.graphql_calls == 0


def test_mcp_check_reserve_sends_the_budget(api, shop, admin_headers):
    gw = GatewayClient(http=api, username="adm", password="pw-12345678", session_id="mcp-budget")
    server = build_server(gw)
    res = asyncio.run(server.call_tool("check_reserve", {"sku": "TT-001", "quantity": 3, "budget": 2000}))
    text = res[0][0].text if isinstance(res, tuple) else res[0].text
    assert '"request_more_evidence"' in text and "covers at most 2" in text


# ---------------------------------------------------------------------- history table
def test_history_has_one_row_per_reading_with_quantity_price_and_time(api, shop, admin_headers):
    body = {"domain": "ecommerce", "provider": "shopify", "action": "get_inventory", "payload": {"sku": "TT-001"}}
    api.post("/gateway/call", json=body, headers=admin_headers)
    priced(shop, "1100.00", available=7)
    eid = api.post("/gateway/call", json=body, headers=admin_headers).json()["entity_id"]
    assert api.get(f"/gateway/history/{eid}").status_code == 401                 # live store data is private
    rows = api.get(f"/gateway/history/{eid}", headers=admin_headers).json()["readings"]
    assert len(rows) == 2
    assert (rows[0]["available"], rows[0]["price"]) == ("7", "1100.0")           # newest first
    assert (rows[1]["available"], rows[1]["price"]) == ("10", "999.0")
    assert rows[0]["time"].endswith("Z") and rows[0]["source_updated_at"] and rows[0]["source"] == "shopify"


def test_history_for_simulator_entities_stays_public(api):
    api.post("/gateway/call", json={"domain": "ecommerce", "action": "get_inventory",
                                    "payload": {"product_id": "SKU-100"}, "agent_id": "pub"})
    r = api.get("/gateway/history/SKU-100")
    assert r.status_code == 200 and r.json()["readings"][0]["available"] is not None


# ------------------------------------------------------------------ agent price limit
def test_price_above_the_agents_limit_is_blocked(shop, db):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 1, "max_unit_price": 900},
                                      "agent", session_id="p1")
    fb = out["agent_feedback"]
    assert out["decision"] == "block"
    assert "Live price 999 is above the agent's price limit of 900" in fb["why"]
    assert "Do not buy" in fb["next_step"]


def test_price_within_the_limit_is_allowed(shop, db):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 1, "max_unit_price": 1000},
                                      "agent", session_id="p1")
    assert out["decision"] == "allow"
    assert any(c["name"] == "price_limit" and c["passed"] for c in out["checks"])


def test_price_limit_also_applies_to_plain_reads(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001", "max_unit_price": 500}, "agent")
    assert out["decision"] == "block"


def test_price_rise_past_the_limit_is_caught_live(shop, db):
    h = LiveShopifyHandler(db)
    assert h.call("check_reserve", {"sku": "TT-001", "quantity": 1, "max_unit_price": 1000},
                  "agent", session_id="p2")["decision"] == "allow"
    priced(shop, "1050.00")                                                  # store raises the price
    out = h.call("check_reserve", {"sku": "TT-001", "quantity": 1, "max_unit_price": 1000}, "agent", session_id="p2")
    assert out["decision"] == "block" and "Do not buy" in out["agent_feedback"]["next_step"]


def test_price_limit_with_unknown_price_is_not_guessed(shop, db):
    it = item()
    it["node"]["variant"]["price"] = None
    shop.items = [it]
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 1, "max_unit_price": 100},
                                      "agent", session_id="p3")
    assert out["decision"] == "request_more_evidence"


@pytest.mark.parametrize("limit", [0, -1, "900", True])
def test_bad_price_limit_never_reaches_shopify(shop, db, limit):
    out = LiveShopifyHandler(db).call("check_reserve", {"sku": "TT-001", "quantity": 1, "max_unit_price": limit},
                                      "agent", session_id="p4")
    assert out["fault_type"] == "schema" and shop.graphql_calls == 0


def test_mcp_check_reserve_sends_the_price_limit(api, shop, admin_headers):
    server = build_server(GatewayClient(http=api, username="adm", password="pw-12345678", session_id="mcp-limit"))
    res = asyncio.run(server.call_tool("check_reserve", {"sku": "TT-001", "quantity": 1, "max_unit_price": 900}))
    text = res[0][0].text if isinstance(res, tuple) else res[0].text
    assert '"block"' in text and "above your limit of 900" in text


def test_live_contradiction_evidence_names_shopify_and_read_time(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "agent", {"quantity_available": 6})
    rule = next(c for c in out["checks"] if c["name"] == "contradiction")
    live = next(e for e in rule["evidence"] if e["claim"] == "quantity_available=10")
    assert live["source"] == "shopify (live store)" and live["timestamp"] == out["fetched_at"]


def test_live_belief_wording_for_price_and_quantity(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "agent",
                                      {"quantity_available": 6, "price": 899})
    assert out["reason"] == ("The agent believed 6 available; the live store has 10. "
                             "The agent believed the price was 899; the live store's price is 999.")


# ----------------------------------------------------------- race condition / problem label
from gateway.models import AgentIntent  # noqa: E402


def test_two_agents_competing_for_the_same_stock_is_a_race(shop, db):
    h = LiveShopifyHandler(db)
    first = h.call("check_reserve", {"sku": "TT-001", "quantity": 8}, "agent-a", session_id="chat-A")
    assert first["decision"] == "allow"                                     # A is cleared for 8 of 10
    second = h.call("check_reserve", {"sku": "TT-001", "quantity": 5}, "agent-b", session_id="chat-B")
    fb = second["agent_feedback"]
    assert second["decision"] == "block" and fb["problem"] == "race_condition"
    assert "cleared" in fb["why"] and "take 8 of the 10" in fb["why"] and "oversell by 3" in fb["why"]
    assert "Reserve at most 2" in fb["next_step"]
    rule = next(c for c in second["checks"] if c["name"] == "race_condition")
    assert {"pending_claim=8", "quantity_available=10", "requested=5"} <= {e["claim"] for e in rule["evidence"]}


def test_a_second_agent_that_fits_is_allowed(shop, db):
    h = LiveShopifyHandler(db)
    h.call("check_reserve", {"sku": "TT-001", "quantity": 6}, "a", session_id="chat-A")
    assert h.call("check_reserve", {"sku": "TT-001", "quantity": 4}, "b", session_id="chat-B")["decision"] == "allow"


def test_an_agent_does_not_race_with_itself(shop, db):
    h = LiveShopifyHandler(db)
    h.call("check_reserve", {"sku": "TT-001", "quantity": 8}, "a", session_id="chat-A")
    again = h.call("check_reserve", {"sku": "TT-001", "quantity": 9}, "a", session_id="chat-A")
    assert again["decision"] == "allow"
    assert db.query(AgentIntent).filter_by(session_id="chat-A").one().quantity == 9   # replaced, not added


def test_expired_claims_no_longer_block(shop, db):
    h = LiveShopifyHandler(db)
    h.call("check_reserve", {"sku": "TT-001", "quantity": 8}, "a", session_id="chat-A")
    claim = db.query(AgentIntent).one()
    claim.expires_at = claim.created_at                                       # let it expire
    db.commit()
    assert h.call("check_reserve", {"sku": "TT-001", "quantity": 5}, "b", session_id="chat-B")["decision"] == "allow"


def test_blocked_checks_and_reads_create_no_claim(shop, db):
    h = LiveShopifyHandler(db)
    h.call("check_reserve", {"sku": "TT-001", "quantity": 50}, "a", session_id="chat-A")   # insufficient stock
    h.call("get_inventory", {"sku": "TT-001"}, "a", session_id="chat-A")
    assert db.query(AgentIntent).count() == 0


def test_stale_information_is_labelled_for_the_agent(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "a", session_id="chat-S")
    stock(shop, 3)
    fb = h.call("check_reserve", {"sku": "TT-001", "quantity": 2}, "a", session_id="chat-S")["agent_feedback"]
    assert fb["decision"] == "request_more_evidence" and fb["problem"] == "stale_information"
    assert fb["you_saw"]["available"] == 10 and fb["now"]["available"] == 3


def test_problem_is_empty_when_allowed(shop, db):
    fb = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")["agent_feedback"]
    assert fb["problem"] is None


def test_race_through_two_mcp_sessions(api, shop, admin_headers):
    a = GatewayClient(http=api, username="adm", password="pw-12345678", session_id="claude-chat-1")
    b = GatewayClient(http=api, username="adm", password="pw-12345678", session_id="claude-chat-2")
    assert a.call("check_reserve", {"sku": "TT-001", "quantity": 7})["decision"] == "allow"
    fb = b.call("check_reserve", {"sku": "TT-001", "quantity": 7})
    assert fb["decision"] == "block" and fb["problem"] == "race_condition"
