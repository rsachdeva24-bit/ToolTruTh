"""Verified provider writes with durable duplicate protection and fail-closed recovery."""
import hashlib
import json
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.exc import IntegrityError

from gateway.beds24 import Beds24Handler, Stay
from gateway.live import LiveShopifyHandler
from gateway.models import AgentIntent, EventLog, ProviderWrite, ProviderWriteLock, RoomClaim
from integrations import writes
from integrations.beds24 import Beds24Error
from integrations.shopify.errors import ShopifyError


class OrderRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(pattern=r'^[A-Za-z0-9_-]{8,100}$')
    sku: str = Field(min_length=1, max_length=120, pattern=r'^[A-Za-z0-9._-]+$')
    quantity: int = Field(strict=True, ge=1, le=100000)
    email: str | None = Field(default=None, max_length=100)
    budget_limit: Decimal | None = Field(default=None, ge=0, le=100000000000, allow_inf_nan=False)
    max_unit_price: Decimal | None = Field(default=None, ge=0, le=100000000000, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r'^[A-Z]{3}$')

    @field_validator('email')
    @classmethod
    def email_valid(cls, value):
        if value is not None and (not value or '@' not in value or any(c.isspace() for c in value)):
            raise ValueError('Use a valid email address.')
        return value


class BookingRequest(Stay):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(pattern=r'^[A-Za-z0-9_-]{8,100}$')
    first_name: str = Field(min_length=1, max_length=100, pattern=r'.*\S.*')
    last_name: str = Field(min_length=1, max_length=100, pattern=r'.*\S.*')
    email: str = Field(min_length=3, max_length=100)
    _email_valid = field_validator('email')(OrderRequest.email_valid.__func__)


def response(provider, state, why, request_id, record=None, verification=None):
    created = state == 'created'
    decision = 'allow' if created else 'block' if state in ('blocked', 'rejected', 'conflict') else 'request_more_evidence'
    next_step = ('Created successfully. Show the provider record ID to the user; do not create a duplicate.' if created
        else 'Outcome is uncertain or still processing. Do not submit again with a new request ID. Check this request status and reconcile in the provider dashboard.' if state in ('unknown', 'processing', 'submitting', 'not_found')
        else 'No record was created. Resolve the reported issue before making a new request.')
    return {'provider': provider, 'decision': decision, 'reason': why, 'state': state,
            'created': created, 'request_id': request_id, 'record': record, 'verification': verification,
            'agent_feedback': {'decision': decision, 'problem': None if created else state,
                'why': why, 'next_step': next_step, 'state': state, 'created': created,
                'request_id': request_id, 'record': record, 'verification': verification}}


def write_status(db, provider, request_id):
    row = db.query(ProviderWrite).filter_by(request_key=f'{provider}:{request_id}').first()
    if row is None:
        return response(provider, 'not_found', 'No stored write with this request ID. Do not assume the provider has no matching record.', request_id)
    if provider == 'shopify' and row.state == 'unknown':
        # Read-only recovery: match BOTH the exact request tag and source identifier.
        from integrations.shopify import get_client
        try:
            record = writes.find_shopify_order(get_client(), row.request_key)
        except (ShopifyError, writes.WriteUnknown):
            record = None
        if record:
            previous = json.loads(row.result_json)
            out = response(provider, 'created', 'Existing Shopify order verified by its exact request reference. No new order was submitted.', request_id,
                           record, previous.get('verification'))
            row.state = 'created'
            row.result_json = json.dumps(out)
            db.query(ProviderWriteLock).filter_by(request_key=row.request_key).delete(synchronize_session=False)
            entity = (previous.get('verification') or {}).get('entity_id')
            if entity:
                db.query(AgentIntent).filter_by(session_id=row.session_id, entity_id=entity).delete(synchronize_session=False)
            db.add(EventLog(domain='ecommerce', action='reconcile_order', agent_id='provider-reconciliation',
                payload_json=json.dumps({'provider': provider, 'request_id': request_id}),
                result_json=json.dumps(out), status='allowed', reason=out['reason']))
            db.commit()
            return out
    if row.state in ('processing', 'submitting'):
        return response(provider, row.state, 'This write is in progress or was interrupted. Do not resubmit.', request_id)
    return json.loads(row.result_json)


def execute(db, provider, action, payload, agent_id, session_id):
    request_id = payload.get('request_id')
    if action == 'get_write_status':
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 100:
            return response(provider, 'blocked', 'Provide the original request_id.', None)
        return write_status(db, provider, request_id)
    expected = 'create_order' if provider == 'shopify' else 'create_booking'
    if action != expected or not session_id:
        return response(provider, 'blocked', 'A supported write action and stable session_id are required.', request_id)
    try:
        body = (OrderRequest if provider == 'shopify' else BookingRequest).model_validate(payload)
        if provider == 'beds24' and body.quantity * body.adults > 99:
            raise ValueError('Total guests must not exceed 99.')
    except (ValidationError, ValueError):
        return response(provider, 'blocked', 'Provide an exact positive quantity, valid dates/guest details where needed, and a unique request_id (8–100 letters, digits, underscores or hyphens).', request_id)
    normalized = body.model_dump(mode='json')
    fingerprint = hashlib.sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()
    key = f'{provider}:{body.request_id}'
    resource = f'shopify:{body.sku.casefold()}' if provider == 'shopify' else f'beds24:{body.room_id}'
    existing = db.query(ProviderWrite).filter_by(request_key=key).first()
    if existing:
        if existing.fingerprint != fingerprint:
            return response(provider, 'conflict', 'This request_id belongs to a different payload. It cannot be reused.', body.request_id)
        return write_status(db, provider, body.request_id)
    db.add(ProviderWrite(request_key=key, provider=provider, fingerprint=fingerprint,
                         resource=resource, session_id=session_id, state='processing'))
    db.add(ProviderWriteLock(resource=resource, request_key=key))
    try:
        db.commit()  # Durable before any provider call, coordinating independent API workers.
    except IntegrityError:
        db.rollback()
        existing = db.query(ProviderWrite).filter_by(request_key=key).first()
        if existing and existing.fingerprint == fingerprint:
            return write_status(db, provider, body.request_id)
        return response(provider, 'conflict', 'Another write is active or uncertain for this resource. Reconcile it before submitting another.', body.request_id)

    verified = None
    verified_allow = False
    submitting = False
    def finish(state, why, record=None):
        out = response(provider, state, why, body.request_id, record, verified)
        row = db.query(ProviderWrite).filter_by(request_key=key).one()
        row.state = state
        row.result_json = json.dumps(out)
        if state != 'unknown':
            db.query(ProviderWriteLock).filter_by(request_key=key).delete(synchronize_session=False)
            if verified_allow:
                if provider == 'beds24':
                    db.query(RoomClaim).filter_by(room_id=body.room_id, session_id=session_id).delete(synchronize_session=False)
                else:
                    db.query(AgentIntent).filter_by(session_id=session_id, entity_id=verified['entity_id']).delete(synchronize_session=False)
        db.add(EventLog(domain='ecommerce' if provider == 'shopify' else 'travel', action=action,
            payload_json=json.dumps({'provider': provider, 'request_id': body.request_id,
                                     'resource': resource, 'quantity': body.quantity}),
            result_json=json.dumps(out), agent_id=agent_id,
            status='allowed' if state == 'created' else 'blocked', reason=why))
        db.commit()
        return out

    try:
        if provider == 'shopify':
            handler = LiveShopifyHandler(db)
            check = {'sku': body.sku, 'quantity': body.quantity}
            for name in ('budget_limit', 'max_unit_price'):
                if getattr(body, name) is not None:
                    check[name] = float(getattr(body, name))
            verified = handler.call('check_reserve', check, agent_id, session_id=session_id)
        else:
            handler = Beds24Handler(db)
            check = body.model_dump(mode='json', exclude={'request_id', 'first_name', 'last_name', 'email'})
            verified = handler.call('check_booking', check, agent_id, session_id=session_id)
        verified_allow = verified['decision'] == 'allow'
        if not verified_allow:
            return finish('blocked', 'Verification stopped creation: ' + verified['reason'])
        if provider == 'shopify':
            writes.check_order_access(handler.client)
            obs = verified['result']
            # The checked stock is location-specific; restrict writes to a single stocked location.
            data = handler.client.graphql(writes.ORDER_METADATA, {'id': obs['product_id']})
            variant = data.get('productVariant') or {}
            edges = ((variant.get('inventoryItem') or {}).get('inventoryLevels') or {}).get('edges') or []
            currency = (data.get('shop') or {}).get('currencyCode')
            price = Decimal(str(variant.get('price')))
            if (variant.get('id') != obs['product_id'] or variant.get('inventoryPolicy') != 'DENY'
                    or len(edges) != 1 or edges[0]['node']['location']['id'] != obs['location_id']):
                return finish('rejected', 'Order creation requires a tracked variant with overselling disabled and exactly one stocked location matching the verified location.')
            if not isinstance(currency, str) or len(currency) != 3 or not price.is_finite() or price < 0 or price != Decimal(str(obs['price'])):
                return finish('rejected', 'Current product price/currency could not be verified. Recheck before ordering.')
            if body.currency and body.currency != currency:
                return finish('rejected', 'Budget currency differs from the store currency. No conversion is assumed.')
            if body.budget_limit is not None and price * body.quantity > body.budget_limit:
                return finish('rejected', 'The exact order subtotal exceeds the budget.')
            order = {'lineItems': [{'variantId': obs['product_id'], 'quantity': body.quantity,
                      'priceSet': {'shopMoney': {'amount': str(price), 'currencyCode': currency}}}],
                     'financialStatus': 'PENDING', 'currency': currency,
                     'tags': ['ToolTruth', body.request_id], 'sourceIdentifier': key,
                     'note': f'Created by ToolTruth; request {key}. Payment and fulfillment pending.'}
            if body.email:
                order['email'] = body.email
        else:
            current = verified['result']['inventory']
            booking = {'roomId': body.room_id, 'roomQty': body.quantity, 'status': 'confirmed',
                       'arrival': body.arrival.isoformat(), 'departure': body.departure.isoformat(),
                       'numAdult': body.adults * body.quantity, 'numChild': 0,
                       'firstName': body.first_name, 'lastName': body.last_name, 'email': body.email,
                       'price': float(Decimal(current['total_per_room']) * body.quantity),
                       'notes': f'ToolTruth request {key}. Payment not collected.',
                       'actions': {'checkAvailability': True, 'assignBooking': False,
                                   'notifyGuest': False, 'notifyHost': False}}
        row = db.query(ProviderWrite).filter_by(request_key=key).one()
        row.state = 'submitting'
        db.commit()
        submitting = True
        if provider == 'shopify':
            record = writes.create_shopify_order(handler.client, order)
        else:
            record = writes.create_beds24_booking(handler.client, booking)
        return finish('created', 'Shopify order created; payment and fulfillment pending.' if provider == 'shopify'
                      else 'Beds24 confirmed booking created; payment not collected.', record)
    except writes.WriteRejected as exc:
        return finish('rejected', str(exc))
    except writes.WriteUnknown as exc:
        return finish('unknown', str(exc))
    except (ShopifyError, Beds24Error):
        if submitting:
            return finish('unknown', 'The provider did not confirm the outcome. Check the platform before any retry.')
        return finish('rejected', 'Provider verification/permissions are unavailable. No order or booking was submitted.')
    except Exception:
        # After submission a database failure or malformed reply may hide a successful provider save.
        db.rollback()
        return finish('unknown' if submitting else 'rejected',
                      'The outcome could not be confirmed. Do not resubmit; reconcile the request.' if submitting
                      else 'Preflight failed. No order or booking was submitted.')
