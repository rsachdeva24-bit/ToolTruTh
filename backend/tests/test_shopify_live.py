"""Tests for the Shopify integration. No internet and no real Shopify account needed:
a fake Shopify is plugged in with httpx.MockTransport."""
import base64
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from auth import hash_password
from database import SessionLocal
from gateway.live import LiveShopifyHandler
from gateway.models import EvidenceEdge, EvidenceNode, EventLog, ShopifyWebhookEvent
from integrations.shopify import ShopifyClient, set_client
from integrations.shopify.config import ShopifySettings, normalize_store_domain
from integrations.shopify.errors import ShopifyAuthError, ShopifyNotConfiguredError
from main import app
from models import Admin

SECRET = "shpss_test_secret"
SETTINGS = ShopifySettings(store_domain="tt-test.myshopify.com", client_id="cid",
                           client_secret=SECRET, api_version="2026-10")


def level(loc_id, name, available=10, committed=0, reserved=0, updated="2026-11-01T10:00:00Z", on_hand=None):
    on_hand = available + committed + reserved if on_hand is None else on_hand
    q = lambda n, v: {"name": n, "quantity": v, "updatedAt": updated}
    return {"node": {"id": f"gid://shopify/InventoryLevel/{loc_id}?inventory_item_id=1", "updatedAt": updated,
                     "location": {"id": f"gid://shopify/Location/{loc_id}", "name": name},
                     "quantities": [q("available", available), q("on_hand", on_hand), q("committed", committed),
                                    q("reserved", reserved), q("damaged", 0), q("safety_stock", 0),
                                    q("quality_control", 0), q("incoming", 0)]}}


def item(sku="TT-001", levels=None, tracked=True, item_id=1):
    return {"node": {"id": f"gid://shopify/InventoryItem/{item_id}", "sku": sku, "tracked": tracked,
                     "variant": {"id": "gid://shopify/ProductVariant/9", "title": "Default", "price": "999.00",
                                 "product": {"id": "gid://shopify/Product/5", "title": "Laptop"}},
                     "inventoryLevels": {"edges": levels if levels is not None else [level(456, "Warehouse A")]}}}


class FakeShopify:
    """Pretends to be Shopify. Tests change .items / .behaviour to simulate the real world."""

    def __init__(self):
        self.items = [item()]
        self.token_calls = 0
        self.graphql_calls = 0
        self.token_status = 200
        self.graphql_status = 200
        self.throttle_first = 0
        self.expires_in = 86399
        self.seen_tokens = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/access_token"):
            self.token_calls += 1
            body = dict(x.split("=") for x in request.content.decode().split("&"))
            assert body["grant_type"] == "client_credentials"
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_client"})
            return httpx.Response(200, json={"access_token": f"tok{self.token_calls}",
                                             "scope": "read_products,read_inventory,read_locations",
                                             "expires_in": self.expires_in})
        self.graphql_calls += 1
        self.seen_tokens.append(request.headers.get("x-shopify-access-token"))
        assert request.url.path == "/admin/api/2026-10/graphql.json"
        if self.throttle_first > 0:
            self.throttle_first -= 1
            return httpx.Response(200, json={"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]})
        if self.graphql_status != 200:
            return httpx.Response(self.graphql_status, json={})
        query = json.loads(request.content)["query"]
        if "shop {" in query or "shop{" in query:
            return httpx.Response(200, json={"data": {"shop": {"name": "TT Test", "myshopifyDomain": "tt-test.myshopify.com"}}})
        return httpx.Response(200, json={"data": {"inventoryItems": {"edges": self.items}}})


@pytest.fixture(autouse=True)
def never_use_real_shopify(monkeypatch):
    """A developer's real backend/.env must never leak into tests."""
    for k in ("SHOPIFY_STORE_DOMAIN", "SHOPIFY_CLIENT_ID", "SHOPIFY_CLIENT_SECRET",
              "SHOPIFY_API_VERSION", "SHOPIFY_DEFAULT_LOCATION_ID", "PUBLIC_API_URL"):
        monkeypatch.delenv(k, raising=False)
    set_client(None)
    yield
    set_client(None)


@pytest.fixture
def shop(monkeypatch):
    for k, v in {"SHOPIFY_STORE_DOMAIN": SETTINGS.store_domain, "SHOPIFY_CLIENT_ID": "cid",
                 "SHOPIFY_CLIENT_SECRET": SECRET, "SHOPIFY_API_VERSION": "2026-10",
                 "PUBLIC_API_URL": "https://api.example.com"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SHOPIFY_DEFAULT_LOCATION_ID", raising=False)
    fake = FakeShopify()
    set_client(ShopifyClient(SETTINGS, transport=httpx.MockTransport(fake.handler), sleep=lambda s: None))
    yield fake
    set_client(None)


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def api():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin_headers(api):
    d = SessionLocal()
    d.add(Admin(username="adm", password_hash=hash_password("pw-12345678")))
    d.commit()
    d.close()
    tok = api.post("/auth/login", json={"username": "adm", "password": "pw-12345678"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


# ----------------------------------------------------------------- settings / token
def test_store_domain_is_normalised():
    assert normalize_store_domain("https://My-Store.myshopify.com/") == "my-store.myshopify.com"
    assert normalize_store_domain("my-store") == "my-store.myshopify.com"


def test_evil_store_domain_is_not_configured():
    s = ShopifySettings(store_domain="evil.example.com", client_id="a", client_secret="b")
    assert not s.configured


def test_token_is_cached_and_renewed(shop):
    now = [1000.0]
    c = ShopifyClient(SETTINGS, transport=httpx.MockTransport(shop.handler), clock=lambda: now[0], sleep=lambda s: None)
    c.graphql("query { shop { name } }")
    c.graphql("query { shop { name } }")
    assert shop.token_calls == 1                       # cached
    now[0] += 86399 - 30                               # inside the 60-second renewal margin
    c.graphql("query { shop { name } }")
    assert shop.token_calls == 2                       # renewed
    assert c.tokens.scopes == ["read_products", "read_inventory", "read_locations"]


def test_bad_credentials_error_never_contains_secret(shop):
    shop.token_status = 401
    c = ShopifyClient(SETTINGS, transport=httpx.MockTransport(shop.handler), sleep=lambda s: None)
    with pytest.raises(ShopifyAuthError) as e:
        c.graphql("query { shop { name } }")
    assert SECRET not in str(e.value) and "invalid_client" in str(e.value)


def test_not_configured_raises():
    c = ShopifyClient(ShopifySettings(), transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(ShopifyNotConfiguredError):
        c.graphql("query { shop { name } }")


def test_throttle_is_retried(shop):
    shop.throttle_first = 2
    c = ShopifyClient(SETTINGS, transport=httpx.MockTransport(shop.handler), sleep=lambda s: None)
    assert c.graphql("query { shop { name } }")["shop"]["name"] == "TT Test"
    assert shop.graphql_calls == 3


def test_expired_token_is_renewed_once_on_401(shop):
    calls = {"n": 0}
    base = shop.handler

    def handler(req):
        if req.url.path.endswith("graphql.json"):
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(401, json={})
        return base(req)
    c = ShopifyClient(SETTINGS, transport=httpx.MockTransport(handler), sleep=lambda s: None)
    assert c.graphql("query { shop { name } }")["shop"]["name"] == "TT Test"
    assert shop.token_calls == 2


# --------------------------------------------------------------------- live reads
def test_live_read_is_allowed_and_records_evidence(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "agent-1")
    assert out["allowed"] and out["decision"] == "allow"
    assert out["entity_id"] == "shopify:TT-001:456"
    assert out["result"]["quantities"]["available"] == 10
    assert out["source_updated_at"].startswith("2026-11-01T10:00:00") and out["fetched_at"]
    assert out["source_updated_at"] != out["fetched_at"]
    claims = {e["claim"] for e in out["evidence_trail"]}
    assert "quantity_available=10" in claims and "on_hand=10" in claims
    node = db.query(EvidenceNode).filter_by(entity_id="shopify:TT-001:456", claim="quantity_available=10").one()
    assert node.provider == "shopify" and node.source == "shopify" and node.location_id == "456"
    assert node.resource_id == "1" and node.source_updated_at and node.fetched_at
    assert db.query(EventLog).filter_by(agent_id="agent-1").one().status == "allowed"


def test_repeated_reads_by_same_agent_are_not_blocked(shop, db):
    h = LiveShopifyHandler(db)
    assert h.call("get_inventory", {"sku": "TT-001"}, "same-agent")["allowed"]
    assert h.call("get_inventory", {"sku": "TT-001"}, "same-agent")["allowed"]


def test_old_source_timestamp_does_not_block_a_fresh_read(shop, db):
    shop.items = [item(levels=[level(456, "A", updated="2020-01-01T00:00:00Z")])]
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    assert out["allowed"], out["reason"]


def test_external_change_is_detected_and_linked(shop, db):
    h = LiveShopifyHandler(db)
    h.call("get_inventory", {"sku": "TT-001"}, "a")
    shop.items = [item(levels=[level(456, "A", available=7, updated="2026-11-01T11:00:00Z")])]
    out = h.call("get_inventory", {"sku": "TT-001"}, "a")
    assert out["allowed"]
    assert {"field": "quantity_available", "from": "10", "to": "7"} in out["changes_since_last_observation"]
    assert db.query(EvidenceEdge).count() > 0


def test_agent_with_stale_belief_is_blocked(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a",
                                      {"quantity_available": 12})
    assert not out["allowed"] and out["fault_type"] == "contradiction"
    assert out["reason"] == "The agent believed 12 available; the live store has 10."


def test_change_after_agent_snapshot_requests_more_evidence(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a",
                                      {"observed_at": "2026-11-01T09:00:00Z"})
    assert out["decision"] == "request_more_evidence" and out["fault_type"] == "stale_fact"
    ok = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a",
                                     {"observed_at": "2026-11-01T10:30:00Z"})
    assert ok["allowed"]


def test_bad_observed_at_is_rejected_softly(shop, db):
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a", {"observed_at": "yesterday"})
    assert out["decision"] == "request_more_evidence"


def test_shopify_numbers_that_do_not_add_up_need_more_evidence(shop, db):
    shop.items = [item(levels=[level(456, "A", available=10, on_hand=99)])]
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    assert out["decision"] == "request_more_evidence" and out["fault_type"] == "source_inconsistent"


def test_negative_stock_is_blocked_by_the_shared_invariant(shop, db):
    shop.items = [item(levels=[level(456, "A", available=-2)])]
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    assert not out["allowed"] and out["fault_type"] == "invariant_violation"


def test_unknown_sku(shop, db):
    shop.items = []
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "NOPE-1"}, "a")
    assert not out["allowed"] and out["fault_type"] == "sku_not_found"
    assert db.query(EvidenceNode).count() == 0


def test_fuzzy_search_results_are_filtered_to_exact_sku(shop, db):
    shop.items = [item(sku="TT-0011", item_id=2), item(sku="TT-001", item_id=1)]
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    assert out["allowed"] and out["result"]["inventory_item_numeric_id"] == "1"


def test_duplicate_sku_is_ambiguous(shop, db):
    shop.items = [item(item_id=1), item(item_id=2)]
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    assert not out["allowed"] and out["fault_type"] == "ambiguous_sku"


def test_multiple_locations_need_location_id(shop, db):
    shop.items = [item(levels=[level(456, "A", available=10), level(789, "B", available=3)])]
    h = LiveShopifyHandler(db)
    amb = h.call("get_inventory", {"sku": "TT-001"}, "a")
    assert not amb["allowed"] and amb["fault_type"] == "ambiguous_location"
    assert {l["location_id"] for l in amb["result"]["locations"]} == {"456", "789"}
    b = h.call("get_inventory", {"sku": "TT-001", "location_id": "gid://shopify/Location/789"}, "a")
    assert b["allowed"] and b["entity_id"] == "shopify:TT-001:789" and b["result"]["quantities"]["available"] == 3
    assert not h.call("get_inventory", {"sku": "TT-001", "location_id": "111"}, "a")["allowed"]


def test_untracked_item(shop, db):
    shop.items = [item(tracked=False)]
    assert LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")["fault_type"] == "inventory_not_tracked"


def test_shopify_down_means_request_more_evidence_not_a_crash(shop, db):
    shop.graphql_status = 503
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    assert out["decision"] == "request_more_evidence" and out["fault_type"] == "source_unavailable"
    assert db.query(EvidenceNode).count() == 0


def test_not_configured_is_reported_cleanly(db, monkeypatch):
    for k in ("SHOPIFY_STORE_DOMAIN", "SHOPIFY_CLIENT_ID", "SHOPIFY_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    assert out["decision"] == "request_more_evidence" and "not configured" in out["reason"]


@pytest.mark.parametrize("payload", [
    {}, {"sku": ""}, {"sku": "bad sku"}, {"sku": 'x" OR sku:"y'}, {"sku": "TT-001", "location_id": "abc"},
    {"sku": "TT-001", "max_age_seconds": 0}, {"sku": "TT-001", "max_age_seconds": True}])
def test_bad_input_never_reaches_shopify(shop, db, payload):
    out = LiveShopifyHandler(db).call("get_inventory", payload, "a")
    assert not out["allowed"] and out["fault_type"] == "schema"
    assert shop.graphql_calls == 0


def test_write_actions_are_refused_in_this_release(shop, db):
    out = LiveShopifyHandler(db).call("reserve", {"sku": "TT-001", "quantity": 1}, "a")
    assert not out["allowed"] and "not enabled" in out["reason"] and shop.graphql_calls == 0


# ------------------------------------------------------------------------ routes
def test_simulator_default_is_unchanged_and_public(api):
    r = api.post("/gateway/call", json={"domain": "ecommerce", "action": "get_inventory",
                                        "payload": {"product_id": "SKU-100"}, "agent_id": "pub"})
    assert r.status_code == 200 and r.json()["allowed"]


def test_shopify_provider_requires_admin(api, shop):
    body = {"domain": "ecommerce", "provider": "shopify", "action": "get_inventory", "payload": {"sku": "TT-001"}}
    assert api.post("/gateway/call", json=body).status_code == 401
    assert api.post("/gateway/call", json=body, headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert shop.graphql_calls == 0


def test_shopify_call_through_api_and_private_evidence(api, shop, admin_headers):
    body = {"domain": "ecommerce", "provider": "shopify", "action": "get_inventory", "payload": {"sku": "TT-001"}}
    r = api.post("/gateway/call", json=body, headers=admin_headers)
    assert r.status_code == 200 and r.json()["allowed"] and r.json()["provider"] == "shopify"
    eid = r.json()["entity_id"]
    assert api.get(f"/gateway/evidence/{eid}").status_code == 401            # public cannot read
    ev = api.get(f"/gateway/evidence/{eid}", headers=admin_headers)
    assert ev.status_code == 200 and ev.json()["nodes"][0]["provider"] == "shopify"
    assert ev.json()["nodes"][0]["fetched_at"] and ev.json()["nodes"][0]["source_updated_at"]


def test_unknown_provider_and_wrong_domain(api, admin_headers):
    base = {"domain": "ecommerce", "action": "get_inventory", "payload": {"sku": "TT-001"}}
    assert api.post("/gateway/call", json={**base, "provider": "stripe"}).status_code == 400
    assert api.post("/gateway/call", json={**base, "domain": "travel", "provider": "shopify"},
                    headers=admin_headers).status_code == 400


def test_status_endpoint(api, shop, admin_headers):
    assert api.get("/shopify/status").status_code in (401, 403)
    j = api.get("/shopify/status", headers=admin_headers).json()
    assert j["configured"] and j["connection"]["ok"] and j["connection"]["missing_scopes"] == []
    assert SECRET not in json.dumps(j)


def test_register_webhook(api, shop, admin_headers, monkeypatch):
    seen = {}
    base = shop.handler

    def handler(req):
        if req.url.path.endswith("graphql.json") and b"webhookSubscriptionCreate" in req.content:
            seen["vars"] = json.loads(req.content)["variables"]
            return httpx.Response(200, json={"data": {"webhookSubscriptionCreate": {
                "webhookSubscription": {"id": "gid://shopify/WebhookSubscription/1"}, "userErrors": []}}})
        return base(req)
    set_client(ShopifyClient(SETTINGS, transport=httpx.MockTransport(handler), sleep=lambda s: None))
    r = api.post("/shopify/webhooks/register", headers=admin_headers)
    assert r.status_code == 200 and r.json()["uri"] == "https://api.example.com/shopify/webhooks"
    assert seen["vars"]["topic"] == "INVENTORY_LEVELS_UPDATE" and seen["vars"]["sub"] == {"uri": r.json()["uri"]}
    monkeypatch.setenv("PUBLIC_API_URL", "http://insecure.example.com")
    assert api.post("/shopify/webhooks/register", headers=admin_headers).status_code == 400


# ---------------------------------------------------------------------- webhooks
def signed(payload: dict, secret=SECRET, **extra):
    raw = json.dumps(payload).encode()
    sig = base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()
    headers = {"X-Shopify-Hmac-Sha256": sig, "X-Shopify-Topic": "inventory_levels/update",
               "X-Shopify-Shop-Domain": "tt-test.myshopify.com", "X-Shopify-Event-Id": "evt-1",
               "X-Shopify-Triggered-At": "2026-11-01T12:00:00Z", "Content-Type": "application/json"}
    headers.update(extra)
    return raw, headers


EVT = {"inventory_item_id": 1, "location_id": 456, "available": 4, "updated_at": "2026-11-01T12:00:00Z"}


def test_webhook_rejects_bad_signature(api, shop):
    raw, h = signed(EVT, secret="wrong")
    assert api.post("/shopify/webhooks", content=raw, headers=h).status_code == 401
    raw, h = signed(EVT)
    h.pop("X-Shopify-Hmac-Sha256")
    assert api.post("/shopify/webhooks", content=raw, headers=h).status_code == 401


def test_webhook_records_evidence_linked_to_the_sku(api, shop, db):
    LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a")
    raw, h = signed(EVT)
    r = api.post("/shopify/webhooks", content=raw, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "processed"
    assert r.json()["entity_id"] == "shopify:TT-001:456"
    node = db.query(EvidenceNode).filter_by(source="shopify_webhook").one()
    assert node.claim == "quantity_available=4" and node.entity_id == "shopify:TT-001:456"
    assert node.source_updated_at is not None


def test_webhook_duplicate_and_out_of_order(api, shop, db):
    raw, h = signed(EVT)
    assert api.post("/shopify/webhooks", content=raw, headers=h).json()["status"] == "processed"
    assert api.post("/shopify/webhooks", content=raw, headers=h).json()["status"] == "duplicate"
    older, h2 = signed({**EVT, "available": 9}, **{"X-Shopify-Event-Id": "evt-0",
                                                   "X-Shopify-Triggered-At": "2026-11-01T11:00:00Z"})
    assert api.post("/shopify/webhooks", content=older, headers=h2).json()["status"] == "stale_ignored"
    assert db.query(EvidenceNode).filter_by(source="shopify_webhook").count() == 1
    assert db.query(ShopifyWebhookEvent).count() == 2


def test_webhook_other_shop_topic_and_garbage_are_ignored_with_200(api, shop):
    raw, h = signed(EVT, **{"X-Shopify-Shop-Domain": "other.myshopify.com"})
    assert api.post("/shopify/webhooks", content=raw, headers=h).json()["status"] == "ignored"
    raw, h = signed(EVT, **{"X-Shopify-Topic": "orders/create", "X-Shopify-Event-Id": "e2"})
    assert api.post("/shopify/webhooks", content=raw, headers=h).json()["status"] == "ignored"
    raw, h = signed({"hello": "world"}, **{"X-Shopify-Event-Id": "e3"})
    assert api.post("/shopify/webhooks", content=raw, headers=h).json()["status"] == "ignored"


def test_webhook_without_server_secret_is_503(api, monkeypatch):
    monkeypatch.delenv("SHOPIFY_CLIENT_SECRET", raising=False)
    raw, h = signed(EVT)
    assert api.post("/shopify/webhooks", content=raw, headers=h).status_code == 503


def test_webhook_change_makes_agent_snapshot_stale(api, shop, db):
    """The agent looked at 11:30. Shopify's own timestamp is old, but a webhook says 12:00."""
    raw, h = signed(EVT)
    api.post("/shopify/webhooks", content=raw, headers=h)
    out = LiveShopifyHandler(db).call("get_inventory", {"sku": "TT-001"}, "a", {"observed_at": "2026-11-01T11:30:00Z"})
    assert out["decision"] == "request_more_evidence" and "webhook" in out["reason"].lower()


# ------------------------------------------------------------------- smoke script
def test_smoke_script_happy_path_and_hides_secrets(shop, monkeypatch, capsys):
    from scripts import shopify_smoke
    monkeypatch.setattr(shopify_smoke, "load_dotenv", lambda: None)
    assert shopify_smoke.main(["TT-001"]) == 0
    out = capsys.readouterr().out
    assert "Connected to shop: TT Test" in out and '"available": 10' in out
    assert SECRET not in out and "tok1" not in out


def test_smoke_script_reports_missing_scope(shop, monkeypatch, capsys):
    from scripts import shopify_smoke
    monkeypatch.setattr(shopify_smoke, "load_dotenv", lambda: None)
    base = shop.handler

    def handler(req):
        r = base(req)
        if req.url.path.endswith("/oauth/access_token"):
            return httpx.Response(200, json={"access_token": "t", "scope": "read_products", "expires_in": 86399})
        return r
    set_client(ShopifyClient(SETTINGS, transport=httpx.MockTransport(handler), sleep=lambda s: None))
    assert shopify_smoke.main(["TT-001"]) == 2
    assert "MISSING scopes: read_inventory, read_locations" in capsys.readouterr().out
