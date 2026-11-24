"""Single-attempt provider writes. A timeout is an unknown outcome, never a retry."""
import httpx


class WriteRejected(Exception):
    """Provider explicitly confirmed that no record was created."""


class WriteUnknown(Exception):
    """Provider may have saved the record; reconcile before any further submission."""


ORDER_METADATA = '''query OrderMetadata($id: ID!) {
  shop { currencyCode }
  productVariant(id: $id) {
    id price inventoryPolicy
    inventoryItem { inventoryLevels(first: 2) { edges { node { location { id } } } } }
  }
}'''
ORDER_CREATE = '''mutation ToolTruthCreateOrder($order: OrderCreateOrderInput!, $options: OrderCreateOptionsInput) {
  orderCreate(order: $order, options: $options) {
    order { id name displayFinancialStatus totalPriceSet { shopMoney { amount currencyCode } } }
    userErrors { field message }
  }
}'''


ORDER_ACCESS = 'query ToolTruthOrderAccess { orders(first: 1) { nodes { id } } }'
ORDER_LOOKUP = """query ToolTruthOrderLookup($query: String!) {
  orders(first: 2, query: $query) {
    nodes { id name tags sourceIdentifier displayFinancialStatus
            totalPriceSet { shopMoney { amount currencyCode } } }
    pageInfo { hasNextPage }
  }
}"""


def check_order_access(client):
    from integrations.shopify.errors import ShopifyError
    try:
        data = client.graphql(ORDER_ACCESS)
    except ShopifyError:
        raise WriteRejected('Shopify Order read-back is unavailable. Enable protected customer data access for the Order object in Dev Dashboard > Settings > Access requests, and verify order scopes before creating an order.') from None
    if not isinstance(data.get('orders'), dict) or not isinstance(data['orders'].get('nodes'), list):
        raise WriteRejected('Shopify Order access could not be verified. No order was submitted.')


def find_shopify_order(client, request_key):
    request_id = request_key.split(':', 1)[1]
    data = client.graphql(ORDER_LOOKUP, {'query': 'tag:"' + request_id + '"'})
    connection = data.get('orders') or {}
    if connection.get('pageInfo', {}).get('hasNextPage'):
        raise WriteUnknown('Order lookup is ambiguous. Do not resubmit.')
    matches = [n for n in connection.get('nodes', []) if isinstance(n, dict)
               and n.get('sourceIdentifier') == request_key and request_id in (n.get('tags') or [])
               and isinstance(n.get('id'), str) and n['id'].startswith('gid://shopify/Order/')]
    if len(matches) > 1:
        raise WriteUnknown('More than one order matches this request. Reconcile manually; do not resubmit.')
    return matches[0] if matches else None


def create_shopify_order(client, order):
    # Do not use graphql(): its read-oriented retries could duplicate an order.
    token = client.tokens.get_token()
    if 'write_orders' not in client.tokens.scopes:
        raise WriteRejected('Shopify needs write_orders permission. Update and reinstall the app, then reconnect.')
    try:
        response = client._http.post(client.settings.graphql_url,
            json={'query': ORDER_CREATE, 'variables': {'order': order,
                'options': {'inventoryBehaviour': 'DECREMENT_OBEYING_POLICY',
                            'sendReceipt': False, 'sendFulfillmentReceipt': False}}},
            headers={'X-Shopify-Access-Token': token})
    except httpx.HTTPError:
        raise WriteUnknown('Shopify did not return a confirmed outcome. Do not submit again.') from None
    if response.status_code in (401, 403):
        raise WriteRejected('Shopify refused order creation. Check write_orders permission and reconnect.')
    if response.status_code != 200:
        raise WriteUnknown('Shopify returned an uncertain order response. Do not submit again.')
    try:
        body = response.json()
        data = (body.get('data') or {}).get('orderCreate') or {}
        order = data.get('order')
        if isinstance(order, dict) and isinstance(order.get('id'), str) and order['id'].startswith('gid://shopify/Order/'):
            return order
        if any((e.get('extensions') or {}).get('code') == 'ACCESS_DENIED'
               and 'order' in (e.get('path') or []) for e in body.get('errors', []) if isinstance(e, dict)):
            raise WriteUnknown('Shopify may have created the order but denied access to its Order object. Enable protected customer data access, then check this request status. Do not create a duplicate.')
        if data.get('userErrors') and not order:
            # Do not copy arbitrary provider text (may contain personal data) into tool errors.
            raise WriteRejected('Shopify rejected the order. Check stock, product settings and order permissions.')
        if body.get('errors') and not body.get('data'):
            raise WriteRejected('Shopify rejected the mutation. Check the API version and write_orders permission.')
    except (ValueError, TypeError, AttributeError):
        pass
    raise WriteUnknown('Shopify did not confirm an order ID. Reconcile the request before retrying.')


def create_beds24_booking(client, booking):
    # Token refresh happens before the write. The POST is made once, including on 401.
    token = client._access_token()
    try:
        response = client._http.post('/bookings', headers={'token': token, 'accept': 'application/json'}, json=[booking])
    except httpx.HTTPError:
        raise WriteUnknown('Beds24 did not return a confirmed outcome. Do not submit again.') from None
    if response.status_code in (401, 403):
        raise WriteRejected('Beds24 refused booking creation. Enable bookings write, bookings-personal write and bookings-financial write for this property.')
    if response.status_code not in (200, 201):
        raise WriteUnknown('Beds24 returned an uncertain booking response. Do not submit again.')
    try:
        body = response.json()
        if isinstance(body, list) and len(body) == 1 and isinstance(body[0], dict):
            item = body[0]
            saved = item.get('new') or {}
            if item.get('success') is True and type(saved.get('id')) is int and saved['id'] > 0:
                return {'id': saved['id'], 'status': 'confirmed'}
            if item.get('success') is False and item.get('errors') and not item.get('new'):
                raise WriteRejected('Beds24 rejected the booking. Check availability and booking permissions.')
    except (ValueError, TypeError, AttributeError):
        pass
    raise WriteUnknown('Beds24 did not confirm a booking ID. Reconcile the request before retrying.')
