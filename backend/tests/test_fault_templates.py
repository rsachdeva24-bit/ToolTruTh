"""Fault templates, the stale-price rule, rule-level evidence and the versioned benchmark."""
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from benchmark.runner import BenchmarkRunner
from database import SessionLocal
from gateway.interceptor import ToolCallInterceptor
from gateway.models import EvidenceNode
from main import app

BENCH = Path(__file__).resolve().parent.parent / "benchmark"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def simulate(client, domain, action, payload, fault=None, context=None):
    body = {"domain": domain, "action": action, "payload": payload, "agent_id": f"t-{uuid.uuid4().hex[:8]}"}
    if fault:
        body["fault_config"] = {"type": fault}
    if context:
        body["context_snapshot"] = context
    r = client.post("/prototype/simulate", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def failed(out):
    return {c["name"]: c for c in out["checks"] if not c["passed"]}


# --------------------------------------------------------- injector-only fault templates
@pytest.mark.parametrize("domain,action,payload", [
    ("ecommerce", "reserve", {"product_id": "SKU-101", "quantity": 1}),
    ("travel", "confirm", {"booking_id": "BKG-100"}),
    ("devops", "close_issue", {"issue_id": "ISS-101"}),
])
def test_missing_update_is_blocked_in_every_domain(client, domain, action, payload):
    out = simulate(client, domain, action, payload, fault="missing_update")
    assert out["decision"] == "block"
    assert "missing_update" in failed(out) and "was removed" in failed(out)["missing_update"]["reason"]


@pytest.mark.parametrize("domain,action,payload", [
    ("ecommerce", "reserve", {"product_id": "SKU-101", "quantity": 1}),
    ("travel", "get_availability", {"seat_id": "SEAT-12A"}),
    ("devops", "get_issue", {"issue_id": "ISS-100"}),
])
def test_out_of_order_is_blocked_in_every_domain(client, domain, action, payload):
    out = simulate(client, domain, action, payload, fault="out_of_order")
    assert out["decision"] == "block" and "ordering" in failed(out)


@pytest.mark.parametrize("fault,rule", [("race_condition", "race_condition"), ("partial_failure", "partial_failure")])
def test_other_injected_faults_are_blocked(client, fault, rule):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-101", "quantity": 1}, fault=fault)
    assert out["decision"] == "block" and rule in failed(out)


def test_same_call_without_a_fault_is_allowed(client):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-101", "quantity": 1})
    assert out["decision"] == "allow"


# ------------------------------------------------------------------ stale price (demo case 1)
def ago(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def test_stale_price_is_blocked_with_both_prices_as_evidence(client):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-100", "quantity": 1},
                   context={"price": 899, "observed_at": ago(10)})
    assert out["decision"] == "block" and out["fault_type"] == "stale_price"
    rule = failed(out)["stale_price"]
    assert "price=899 (now 999)" in rule["reason"] and "TTL is 300s" in rule["reason"]
    claims = {(e["claim"], e["source"]) for e in rule["evidence"]}
    assert claims == {("price=899", "agent observation"), ("price=999", "simulator")}
    assert all(e["timestamp"] for e in rule["evidence"])
    assert "contradiction" not in failed(out)          # reported once, as the more specific rule


def test_old_observation_that_still_matches_is_allowed(client):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-100", "quantity": 1},
                   context={"price": 999, "observed_at": ago(10)})
    assert out["decision"] == "allow"


def test_recent_observation_that_differs_is_a_contradiction(client):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-100", "quantity": 1},
                   context={"price": 899, "observed_at": ago(1)})
    assert out["decision"] == "block" and "contradiction" in failed(out) and "stale_price" not in failed(out)


def test_stale_non_price_belief_uses_the_general_rule(client):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-101", "quantity": 1},
                   context={"quantity_available": 40, "observed_at": ago(10)})
    assert out["decision"] == "block" and "stale_belief" in failed(out)


def test_unparseable_observed_at_requests_more_evidence(client):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-100", "quantity": 1},
                   context={"price": 899, "observed_at": "last week"})
    assert out["decision"] == "block"                  # the price contradiction is still a hard failure
    assert "observed_at is not a valid ISO-8601 timestamp." in [c["reason"] for c in failed(out).values()]


# --------------------------------------------- demo cases 2 and 3: the rule names its evidence
def test_contradictory_inventory_names_both_claims(client):
    body = {"domain": "ecommerce", "action": "reserve", "payload": {"product_id": "SKU-101", "quantity": 2},
            "agent_id": "t-contra", "fault_config": {"type": "contradictory_observation",
                                                     "params": {"field": "quantity_available", "value": 50}}}
    out = client.post("/prototype/simulate", json=body).json()
    rule = failed(out)["contradiction"]
    assert out["decision"] == "block" and rule["reason"] == "quantity_available changed from 50 to 3"
    assert {e["claim"] for e in rule["evidence"]} == {"quantity_available=50", "quantity_available=3"}


def test_invalid_transition_names_the_current_state(client):
    out = simulate(client, "ecommerce", "sell", {"product_id": "SKU-100"})
    rule = failed(out)["state_transition"]
    assert out["decision"] == "block" and rule["evidence"] == [{"claim": "state=in_stock", "source": "simulator"}]


# -------------------------------------------------------------------- DevOps regressions
def test_staging_deploy_is_allowed_and_prod_rules_still_apply(client):
    assert simulate(client, "devops", "deploy", {"deployment_id": "DEP-100", "environment": "staging"})["decision"] == "allow"
    prod = simulate(client, "devops", "deploy", {"deployment_id": "DEP-101", "environment": "prod"})
    assert prod["decision"] == "block"


def test_merge_of_an_open_issue_is_an_illegal_transition(client):
    out = simulate(client, "devops", "merge", {"issue_id": "ISS-100"})
    assert out["decision"] == "block" and "state_transition" in failed(out)


# ----------------------------------------------------------------- versioned benchmark
def manifest():
    return json.loads((BENCH / "manifest.json").read_text())


def test_task_files_match_the_manifest_so_edits_force_a_version_bump():
    m = manifest()
    for domain, entry in m["domains"].items():
        data = (BENCH / entry["file"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], \
            f"{entry['file']} changed: bump the version and update manifest.json"
        tasks = json.loads(data)
        assert len(tasks) == entry["tasks"] >= 25
        assert m["changelog"][0]["version"] == m["version"]


def test_every_task_has_a_documented_fault_template():
    doc = (BENCH / "FAULT_TEMPLATES.md").read_text()
    for entry in manifest()["domains"].values():
        for t in json.loads((BENCH / entry["file"]).read_text()):
            assert t.get("fault_template") and f"`{t['fault_template']}`" in doc, t["id"]
            assert (t["fault_template"] == "valid_action") == (t["expected_outcome"] == "allowed"), t["id"]


@pytest.mark.parametrize("domain", ["ecommerce", "travel", "devops"])
def test_benchmark_reports_its_version_and_leaves_no_fixtures_behind(domain):
    db = SessionLocal()
    try:
        out = BenchmarkRunner(db).run(domain, "tooltruth", persist=False)
        assert out["benchmark_version"] == manifest()["version"]
        assert out["precision"] == 1.0 and out["recall"] == 1.0 and out["false_block_rate"] == 0.0
        assert all(r["fault_template"] for r in out["results"])
        assert db.query(EvidenceNode).filter(EvidenceNode.source == "benchmark").count() == 0
        # ...so a normal call on a contradiction-task entity afterwards is not polluted.
        after = ToolCallInterceptor(db).call("ecommerce", "get_inventory", {"product_id": "SKU-100"}, "after-bench")
        assert after["decision"] == "allow"
    finally:
        db.close()


def test_certificate_records_the_evidence_behind_the_failed_rule(client):
    out = simulate(client, "ecommerce", "reserve", {"product_id": "SKU-100", "quantity": 1},
                   context={"price": 899, "observed_at": ago(10)})
    cert = client.post("/prototype/certificate", json={"run_id": out["run_id"]}).json()
    rule = next(r for r in cert["rules"] if r["name"] == "stale_price")
    assert rule["outcome"] == "failed" and {e["claim"] for e in rule["evidence"]} == {"price=899", "price=999"}
    assert len(cert["sha256_fingerprint"]) == 64
