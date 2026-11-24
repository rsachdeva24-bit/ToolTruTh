"""Shopify routes: connection status (admin), webhook receiver (HMAC), webhook registration (admin)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from auth import current_admin
from integrations.shopify import get_client
from integrations.shopify.config import REQUIRED_SCOPES, load_settings
from integrations.shopify.errors import ShopifyError
from integrations.shopify.queries import REGISTER_WEBHOOK, SHOP_INFO
from integrations.shopify.webhooks import (MAX_BODY_BYTES, SUPPORTED_TOPIC,
                                           process_inventory_webhook, verify_hmac)

router = APIRouter(prefix="/shopify", tags=["shopify"])


@router.get("/status")
def status(_=Depends(current_admin)):
    s = load_settings()
    out = {"configured": s.configured, "store_domain": s.store_domain or None,
           "api_version": s.api_version, "read_only": False, "order_creation_supported": True, "order_write_scope": "write_orders"}
    if not s.configured:
        out["connection"] = {"ok": False, "error": "Set SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID and "
                                                   "SHOPIFY_CLIENT_SECRET in backend/.env, then restart."}
        return out
    try:
        client = get_client()
        shop = (client.graphql(SHOP_INFO).get("shop") or {})
        granted = list(client.tokens.scopes)
        out["connection"] = {"ok": True, "shop_name": shop.get("name"),
                             "scopes": granted, "can_create_orders": "write_orders" in granted,
                             "missing_order_scopes": [] if "write_orders" in granted else ["write_orders"],
                             "missing_scopes": [x for x in REQUIRED_SCOPES if x not in granted]}
    except ShopifyError as exc:
        out["connection"] = {"ok": False, "error": str(exc)}
    return out


@router.post("/webhooks")
async def receive_webhook(request: Request):
    """Public on purpose: Shopify calls it. Every request must carry a valid HMAC signature."""
    settings = load_settings()
    if not settings.client_secret:
        raise HTTPException(503, "Webhook receiver is not configured")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(413, "Payload too large")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, "Payload too large")
    if not verify_hmac(raw, request.headers.get("x-shopify-hmac-sha256", ""), settings.client_secret):
        raise HTTPException(401, "Invalid webhook signature")
    headers = {k.lower(): v for k, v in request.headers.items()}
    return await run_in_threadpool(process_inventory_webhook, raw, headers, settings)


@router.post("/webhooks/register")
def register_webhook(request: Request, _=Depends(current_admin)):
    """Asks Shopify to send inventory_levels/update to this server (run once)."""
    import os
    s = load_settings()
    base = os.getenv("PUBLIC_API_URL", "").rstrip("/")
    if not base.startswith("https://"):
        raise HTTPException(400, "Set PUBLIC_API_URL to your public https:// API address first.")
    uri = f"{base}/shopify/webhooks"
    try:
        data = get_client().graphql(REGISTER_WEBHOOK, {
            "topic": "INVENTORY_LEVELS_UPDATE", "sub": {"uri": uri}})
    except ShopifyError as exc:
        raise HTTPException(502, str(exc))
    result = data.get("webhookSubscriptionCreate") or {}
    errors = result.get("userErrors") or []
    if errors:
        text = "; ".join(e.get("message", "") for e in errors)
        if "already" in text.lower():
            return {"registered": True, "note": "Already registered.", "uri": uri}
        raise HTTPException(400, text)
    sub = result.get("webhookSubscription") or {}
    return {"registered": True, "id": sub.get("id"), "topic": SUPPORTED_TOPIC, "uri": uri}
