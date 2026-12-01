"""Live decision certificates use stored results and require admin access."""
import pytest
from tests.test_shopify_live import api, admin_headers, shop, never_use_real_shopify
from tests.test_beds24 import beds, stay

@pytest.mark.parametrize("provider", ["shopify", "beds24"])
def test_live_certificate_is_stored_private_and_repeatable(api, admin_headers, shop, beds, provider):
    payload = {"sku": "TT-001", "quantity": 100} if provider == "shopify" else stay(rooms=100)
    response = api.post("/gateway/call", headers=admin_headers, json={
        "domain": "ecommerce" if provider == "shopify" else "travel", "provider": provider,
        "action": "check_reserve" if provider == "shopify" else "check_booking", "payload": payload})
    assert response.status_code == 200
    result = response.json()
    body = {"run_id": result["run_id"]}
    assert api.post("/prototype/certificate", json=body).status_code == 401
    response = api.post("/prototype/certificate", headers=admin_headers, json=body)
    assert response.status_code == 200
    cert = response.json()
    assert cert["decision"] == result["decision"]
    assert cert["provider"] == provider
    assert len(cert["sha256_fingerprint"]) == 64
    assert cert["rules"]
    assert api.post("/prototype/certificate", headers=admin_headers, json=body).json() == cert

def test_live_order_transition_gateway_certificate(api, admin_headers, monkeypatch):
    from gateway import order_transition
    class Client:
        def graphql(self, query, variables):
            assert 'mutation' not in query.lower()
            return {'order': {'id': variables['id'], 'name': '#1001', 'cancelledAt': '2026-12-01T00:00:00Z', 'displayFulfillmentStatus': 'UNFULFILLED'}}
    monkeypatch.setattr(order_transition, 'get_client', lambda: Client())
    body = {'provider':'shopify', 'domain':'ecommerce', 'action':'check_order_transition', 'payload':{'order_id':'123'}}
    assert api.post('/gateway/call', json=body).status_code == 401
    out = api.post('/gateway/call', headers=admin_headers, json=body).json()
    assert out['problem'] == 'invalid_state_transition'
    cert = api.post('/prototype/certificate', headers=admin_headers, json={'run_id':out['run_id']}).json()
    assert cert['decision'] == 'block' and cert['evidence']
