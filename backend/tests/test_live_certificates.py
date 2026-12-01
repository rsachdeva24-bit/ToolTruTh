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
