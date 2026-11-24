"""Real order/booking paths over mocked provider HTTP: never create live records in tests."""
import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest
from database import SessionLocal
from gateway.models import AgentIntent, ProviderWrite, ProviderWriteLock, RoomClaim
from integrations.shopify import get_client
from mcp_server import GatewayClient, build_server
from tests.test_shopify_live import api, admin_headers, shop, never_use_real_shopify  # noqa: F401
from tests.test_beds24 import beds, stay  # noqa: F401


@pytest.fixture
def order_provider(shop):
    client = get_client()
    previous = client._http._transport
    state = SimpleNamespace(calls=[], mode='success', policy='DENY', locations=['gid://shopify/Location/456'], scopes=True)
    def handle(req):
        if req.url.path.endswith('/oauth/access_token'):
            r = previous.handle_request(req)
            data = r.json()
            if state.scopes: data['scope'] += ',write_orders'
            return httpx.Response(200, json=data)
        query = json.loads(req.content)['query']
        if 'ToolTruthOrderAccess' in query:
            if state.mode == 'access_denied':
                return httpx.Response(200, json={'errors': [{'message': 'Order object protected', 'extensions': {'code': 'ACCESS_DENIED'}}]})
            return httpx.Response(200, json={'data': {'orders': {'nodes': []}}})
        if 'ToolTruthOrderLookup' in query:
            nodes = getattr(state, 'saved_orders', [])
            return httpx.Response(200, json={'data': {'orders': {'nodes': nodes, 'pageInfo': {'hasNextPage': False}}}})
        if 'OrderMetadata' in query:
            return httpx.Response(200, json={'data': {'shop': {'currencyCode': 'INR'}, 'productVariant': {
                'id': 'gid://shopify/ProductVariant/9', 'price': '999.00', 'inventoryPolicy': state.policy,
                'inventoryItem': {'inventoryLevels': {'edges': [{'node': {'location': {'id': loc}}} for loc in state.locations]}}}}})
        if 'ToolTruthCreateOrder' in query:
            state.calls.append(json.loads(req.content)['variables'])
            if state.mode == 'timeout': raise httpx.ReadTimeout('lost reply')
            if state.mode == '500': return httpx.Response(500, json={})
            if state.mode == 'rejected':
                return httpx.Response(200, json={'data': {'orderCreate': {'order': None, 'userErrors': [{'message': 'No stock'}]}}})
            return httpx.Response(200, json={'data': {'orderCreate': {'order': {'id': 'gid://shopify/Order/123', 'name': '#1001',
                'displayFinancialStatus': 'PENDING'}, 'userErrors': []}}})
        return previous.handle_request(req)
    client._http._transport = httpx.MockTransport(handle)
    return state


@pytest.fixture
def booking_provider(beds):
    client = beds['client']
    previous = client._http._transport
    state = SimpleNamespace(calls=[], mode='success')
    def handle(req):
        if req.method == 'POST' and req.url.path.endswith('/bookings'):
            state.calls.append(json.loads(req.content))
            if state.mode == 'timeout': raise httpx.ReadTimeout('lost reply')
            if state.mode == '403': return httpx.Response(403, json={})
            if state.mode == 'malformed': return httpx.Response(201, json=[{'success': True}])
            if state.mode == 'rejected': return httpx.Response(201, json=[{'success': False, 'errors': [{'message': 'No availability'}]}])
            return httpx.Response(201, json=[{'success': True, 'new': {'id': 98765}}])
        return previous.handle_request(req)
    client._http._transport = httpx.MockTransport(handle)
    return state


def order_payload(**patch):
    return {'request_id': 'test-order-001', 'sku': 'TT-001', 'quantity': 3, **patch}


def booking_payload(**patch):
    return {**stay(), 'request_id': 'test-booking-001', 'quantity': 2,
            'first_name': 'Test', 'last_name': 'Guest', 'email': 'guest@example.test', **patch}


def call(api, headers, provider, payload, action=None, session='test-write'):
    r = api.post('/gateway/call', json={'domain': 'ecommerce' if provider == 'shopify' else 'travel',
        'provider': provider, 'action': action or ('create_order' if provider == 'shopify' else 'create_booking'),
        'payload': payload, 'session_id': session}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_shopify_creates_order_and_retry_is_not_duplicated(order_provider, api, admin_headers):
    first = call(api, admin_headers, 'shopify', order_payload())
    assert first['created'] and first['record']['id'] == 'gid://shopify/Order/123'
    sent = order_provider.calls[0]
    assert sent['options']['inventoryBehaviour'] == 'DECREMENT_OBEYING_POLICY'
    assert sent['options']['sendReceipt'] is False
    assert sent['order']['financialStatus'] == 'PENDING' and 'transactions' not in sent['order']
    assert sent['order']['lineItems'][0]['variantId'] == 'gid://shopify/ProductVariant/9'
    assert sent['order']['lineItems'][0]['quantity'] == 3
    assert call(api, admin_headers, 'shopify', order_payload()) == first
    assert len(order_provider.calls) == 1
    with SessionLocal() as db:
        assert db.query(AgentIntent).count() == 0 and db.query(ProviderWriteLock).count() == 0


def test_beds24_creates_real_booking_shape_and_cleans_claim(booking_provider, api, admin_headers):
    first = call(api, admin_headers, 'beds24', booking_payload())
    assert first['created'] and first['record']['id'] == 98765
    sent = booking_provider.calls[0][0]
    assert sent['roomQty'] == 2 and sent['numAdult'] == 4 and sent['status'] == 'confirmed'
    assert sent['price'] == 20000
    assert sent['actions']['checkAvailability'] is True and sent['actions']['notifyGuest'] is False
    assert 'id' not in sent and 'ToolTruth request beds24:test-booking-001' in sent['notes']
    assert call(api, admin_headers, 'beds24', booking_payload()) == first
    assert len(booking_provider.calls) == 1
    with SessionLocal() as db: assert db.query(RoomClaim).count() == 0


@pytest.mark.parametrize('provider', ['shopify', 'beds24'])
def test_writes_require_admin(provider, api):
    r = api.post('/gateway/call', json={'domain': 'ecommerce' if provider == 'shopify' else 'travel',
        'provider': provider, 'action': 'create_order' if provider == 'shopify' else 'create_booking', 'payload': {}})
    assert r.status_code == 401


@pytest.mark.parametrize('provider', ['shopify', 'beds24'])
def test_over_stock_does_not_write(provider, order_provider, booking_provider, api, admin_headers):
    result = call(api, admin_headers, provider, order_payload(quantity=11) if provider == 'shopify' else booking_payload(quantity=11))
    assert not result['created'] and result['state'] == 'blocked'
    assert not order_provider.calls and not booking_provider.calls


@pytest.mark.parametrize('provider', ['shopify', 'beds24'])
def test_over_budget_does_not_write(provider, order_provider, booking_provider, api, admin_headers):
    payload = order_payload(budget_limit='1', currency='INR') if provider == 'shopify' else booking_payload(budget_limit='1', currency='INR')
    result = call(api, admin_headers, provider, payload)
    assert not result['created'] and not order_provider.calls and not booking_provider.calls


@pytest.mark.parametrize('provider', ['shopify', 'beds24'])
def test_timeout_is_never_retried_and_blocks_new_resource_write(provider, order_provider, booking_provider, api, admin_headers):
    state = order_provider if provider == 'shopify' else booking_provider
    state.mode = 'timeout'
    payload = order_payload() if provider == 'shopify' else booking_payload()
    first = call(api, admin_headers, provider, payload)
    assert first['state'] == 'unknown' and not first['created']
    assert call(api, admin_headers, provider, payload) == first
    other = call(api, admin_headers, provider, {**payload, 'request_id': 'different-request-002'})
    assert other['state'] == 'conflict' and len(state.calls) == 1
    with SessionLocal() as db: assert db.query(ProviderWriteLock).count() == 1
    status = call(api, admin_headers, provider, {'request_id': payload['request_id']}, action='get_write_status')
    assert status['state'] == 'unknown'


@pytest.mark.parametrize('provider', ['shopify', 'beds24'])
def test_provider_rejection_not_success(provider, order_provider, booking_provider, api, admin_headers):
    state = order_provider if provider == 'shopify' else booking_provider
    state.mode = 'rejected'
    out = call(api, admin_headers, provider, order_payload() if provider == 'shopify' else booking_payload())
    assert out['state'] == 'rejected' and not out['created'] and len(state.calls) == 1
    with SessionLocal() as db: assert db.query(ProviderWriteLock).count() == 0


def test_same_key_different_payload_is_rejected(order_provider, api, admin_headers):
    assert call(api, admin_headers, 'shopify', order_payload())['created']
    conflict = call(api, admin_headers, 'shopify', order_payload(quantity=2))
    assert conflict['state'] == 'conflict' and len(order_provider.calls) == 1


@pytest.mark.parametrize('qty', [0, -1, '2-3', True, 100001])
def test_invalid_quantity_never_writes(qty, order_provider, api, admin_headers):
    assert not call(api, admin_headers, 'shopify', order_payload(quantity=qty))['created']
    assert not order_provider.calls


def test_no_overselling_policy_or_multi_location_write(order_provider, api, admin_headers):
    order_provider.policy = 'CONTINUE'
    assert call(api, admin_headers, 'shopify', order_payload())['state'] == 'rejected'
    order_provider.policy = 'DENY'
    order_provider.locations.append('gid://shopify/Location/789')
    assert call(api, admin_headers, 'shopify', order_payload(request_id='test-order-other'))['state'] == 'rejected'
    assert not order_provider.calls


def test_missing_write_scope_does_not_submit(order_provider, api, admin_headers):
    order_provider.scopes = False
    out = call(api, admin_headers, 'shopify', order_payload())
    assert out['state'] == 'rejected' and 'write_orders' in out['reason']
    assert not order_provider.calls


def test_parallel_same_request_only_writes_once(order_provider, api, admin_headers):
    start = threading.Barrier(2)
    def task(_):
        start.wait(timeout=5)
        return call(api, admin_headers, 'shopify', order_payload())
    with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(task, range(2)))
    assert any(r['created'] for r in results)
    assert len(order_provider.calls) == 1


def test_mcp_order_tool_returns_actual_created_id(order_provider, api, admin_headers):
    gw = GatewayClient(http=api)
    gw._token = admin_headers['Authorization'].split(' ', 1)[1]
    res = asyncio.run(build_server(gw).call_tool('create_shopify_order', {'sku': 'TT-001', 'quantity': 2, 'request_id': 'chat-order-001'}))
    blocks = res[0] if isinstance(res, tuple) else res
    result = json.loads(blocks[0].text)
    assert result['created'] and result['record']['id'] == 'gid://shopify/Order/123'


def test_mcp_booking_tool_returns_actual_created_id(booking_provider, api, admin_headers):
    gw = GatewayClient(http=api)
    gw._token = admin_headers['Authorization'].split(' ', 1)[1]
    res = asyncio.run(build_server(gw).call_tool('create_room_booking', booking_payload()))
    blocks = res[0] if isinstance(res, tuple) else res
    result = json.loads(blocks[0].text)
    assert result['created'] and result['record']['id'] == 98765


@pytest.mark.parametrize('mode', ['500', 'timeout'])
def test_shopify_never_retries_mutation_errors(mode, order_provider, api, admin_headers):
    order_provider.mode = mode
    out = call(api, admin_headers, 'shopify', order_payload())
    assert out['state'] == 'unknown' and len(order_provider.calls) == 1


@pytest.mark.parametrize('mode,expected', [('403','rejected'), ('malformed','unknown')])
def test_beds24_does_not_guess_success_or_retry(mode, expected, booking_provider, api, admin_headers):
    booking_provider.mode = mode
    out = call(api, admin_headers, 'beds24', booking_payload())
    assert out['state'] == expected and not out['created'] and len(booking_provider.calls) == 1


def test_stale_shopify_observation_prevents_order(order_provider, shop, api, admin_headers):
    from tests.test_shopify_live import item, level
    call(api, admin_headers, 'shopify', {'sku': 'TT-001'}, action='get_inventory')
    shop.items = [item(levels=[level(456, 'A', available=8)])]
    out = call(api, admin_headers, 'shopify', order_payload())
    assert out['state'] == 'blocked' and not order_provider.calls


def test_guest_details_required_before_booking_write(booking_provider, api, admin_headers):
    payload = booking_payload();payload.pop('email')
    assert call(api, admin_headers, 'beds24', payload)['state'] == 'blocked'
    assert not booking_provider.calls


def test_mcp_status_tool_returns_saved_order(order_provider, api, admin_headers):
    first = call(api, admin_headers, 'shopify', order_payload())
    gw = GatewayClient(http=api)
    gw._token = admin_headers['Authorization'].split(' ', 1)[1]
    res = asyncio.run(build_server(gw).call_tool('get_creation_status', {'provider': 'shopify', 'request_id': order_payload()['request_id']}))
    blocks = res[0] if isinstance(res, tuple) else res
    result = json.loads(blocks[0].text)
    assert result['created'] and result['record'] == first['record'] and len(order_provider.calls) == 1


def test_order_object_permission_checked_before_any_order(order_provider, api, admin_headers):
    order_provider.mode = 'access_denied'
    out = call(api, admin_headers, 'shopify', order_payload())
    assert out['state'] == 'rejected' and 'protected customer data' in out['reason']
    assert not order_provider.calls


def test_unknown_order_reconciles_by_exact_tag_and_reference(order_provider, api, admin_headers):
    order_provider.mode = 'timeout'
    assert call(api, admin_headers, 'shopify', order_payload())['state'] == 'unknown'
    order_provider.saved_orders = [{'id': 'gid://shopify/Order/123', 'name': '#1001',
        'tags': ['ToolTruth', order_payload()['request_id']],
        'sourceIdentifier': 'shopify:' + order_payload()['request_id']}]
    out = call(api, admin_headers, 'shopify', {'request_id': order_payload()['request_id']}, action='get_write_status')
    assert out['created'] and out['record']['name'] == '#1001'
    assert len(order_provider.calls) == 1
    assert call(api, admin_headers, 'shopify', order_payload())['created']
    assert len(order_provider.calls) == 1
    with SessionLocal() as db: assert db.query(ProviderWriteLock).count() == 0


@pytest.mark.parametrize('bad', ['wrong_source', 'wrong_tag', 'duplicate'])
def test_reconciliation_does_not_trust_fuzzy_or_duplicate_matches(bad, order_provider, api, admin_headers):
    order_provider.mode = 'timeout'
    call(api, admin_headers, 'shopify', order_payload())
    node = {'id': 'gid://shopify/Order/123', 'tags': [order_payload()['request_id']],
            'sourceIdentifier': 'shopify:' + order_payload()['request_id']}
    if bad == 'wrong_source': node['sourceIdentifier'] = 'other'
    if bad == 'wrong_tag': node['tags'] = ['other']
    order_provider.saved_orders = [node, node] if bad == 'duplicate' else [node]
    out = call(api, admin_headers, 'shopify', {'request_id': order_payload()['request_id']}, action='get_write_status')
    assert out['state'] == 'unknown' and not out['created']
    with SessionLocal() as db: assert db.query(ProviderWriteLock).count() == 1
