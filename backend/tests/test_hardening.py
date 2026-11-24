"""Regression tests for malformed inputs and fail-closed provider responses."""
import httpx
import pytest

from gateway.live import LiveShopifyHandler
from mcp_server import GatewayClient
from tests.test_shopify_live import (admin_headers, api, db, item,
                                     never_use_real_shopify, shop)


@pytest.mark.parametrize('payload', [
    {'sku': 'TT-001\n'}, {'sku': 'TT-001', 'location_id': '456\n'},
])
def test_live_identifiers_reject_trailing_newlines(shop, db, payload):
    out = LiveShopifyHandler(db).call('get_inventory', payload)
    assert out['fault_type'] == 'schema'
    assert shop.graphql_calls == 0


def test_null_optional_age_uses_default(shop, db):
    out = LiveShopifyHandler(db).call('get_inventory', {'sku': 'TT-001', 'max_age_seconds': None})
    assert out['decision'] == 'allow'


@pytest.mark.parametrize('price', ['NaN', 'Infinity', '-Infinity', '-1'])
def test_invalid_source_price_never_allows_action(shop, db, price):
    product = item()
    product['node']['variant']['price'] = price
    shop.items = [product]
    out = LiveShopifyHandler(db).call('check_reserve', {'sku': 'TT-001', 'quantity': 1})
    assert out['decision'] != 'allow'
    assert out['result']['error'] == 'invalid_price'


@pytest.mark.parametrize('body', ['not-json', '[]', 'null', '{}',
    '{"agent_feedback":{"decision":"allow"}}', '{"agent_feedback":{"decision":{}}}'])
def test_mcp_rejects_incomplete_success_response(body):
    def handler(request):
        if request.url.path == '/auth/login':
            return httpx.Response(200, json={'access_token': 'test-token'})
        return httpx.Response(200, text=body)
    with httpx.Client(base_url='http://gateway', transport=httpx.MockTransport(handler)) as http:
        result = GatewayClient(http=http).call('get_inventory', {'sku': 'TT-001'})
    assert result['decision'] == 'request_more_evidence'
    assert 'Do not act' in result['next_step']


def test_event_limit_rejects_negative_values(api, admin_headers):
    assert api.get('/gateway/events?limit=-1', headers=admin_headers).status_code == 422


@pytest.mark.parametrize('entity', [[], {}, True, 123])
def test_public_gateway_rejects_invalid_entity_ids(api, entity):
    response = api.post('/gateway/call', json={
        'domain': 'ecommerce', 'action': 'get_inventory', 'payload': {'product_id': entity}})
    assert response.status_code == 400
