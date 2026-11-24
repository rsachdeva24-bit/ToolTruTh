"""Step-by-step check of the Shopify connection (no ToolTruth server needed).

Run from the backend folder:
    python -m scripts.shopify_smoke TT-001
It never prints your client secret or access token.
"""
import json
import sys

from dotenv import load_dotenv

HINTS = {
    "ShopifyNotConfiguredError": "Fill SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET in backend/.env.",
    "ShopifyAuthError": "Check the Client ID/secret, that the app is INSTALLED on the store, and that the store "
                        "and app are in the same Dev Dashboard organisation.",
    "ShopifyAPIError": "Read the message above: it usually names the missing scope or the wrong field.",
    "ShopifyUnavailableError": "Network problem or Shopify outage. Try again in a minute.",
}


def main(argv: list[str]) -> int:
    load_dotenv()
    from integrations.shopify import get_client
    from integrations.shopify.config import REQUIRED_SCOPES, load_settings
    from integrations.shopify.errors import InventoryLookupError, ShopifyError
    from integrations.shopify.inventory import fetch_inventory
    from integrations.shopify.queries import SHOP_INFO

    sku = argv[0] if argv else "TT-001"
    settings = load_settings()
    print(f"Store: {settings.store_domain or '(not set)'}   API version: {settings.api_version}")
    try:
        client = get_client()
        shop = client.graphql(SHOP_INFO)["shop"]
        print(f"[1/3] Token OK. Connected to shop: {shop['name']}")
        missing = [s for s in REQUIRED_SCOPES if s not in client.tokens.scopes]
        print(f"[2/3] Granted scopes: {', '.join(client.tokens.scopes) or '(none)'}")
        if missing:
            print(f"      MISSING scopes: {', '.join(missing)}  -> add them in the Dev Dashboard, release a new "
                  f"version and approve it on the store.")
            return 2
        obs = fetch_inventory(client, sku, default_location_id=settings.default_location_id)
        print(f"[3/3] Inventory for {sku}:")
        print(json.dumps(obs, indent=2))
        return 0
    except InventoryLookupError as exc:
        print(f"[3/3] Shopify answered, but: {exc.message}")
        if exc.details:
            print(json.dumps(exc.details, indent=2))
        return 3
    except ShopifyError as exc:
        print(f"FAILED: {exc}")
        print("Hint:", HINTS.get(type(exc).__name__, ""))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
