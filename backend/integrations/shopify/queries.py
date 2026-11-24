"""All GraphQL text lives here so it is easy to review and update."""

QUANTITY_NAMES = ["available", "on_hand", "committed", "reserved",
                  "damaged", "safety_stock", "quality_control", "incoming"]

# Needs scopes: read_inventory, read_products (variant), read_locations (location).
INVENTORY_BY_SKU = """
query InventoryBySku($query: String!) {
  inventoryItems(first: 5, query: $query) {
    edges {
      node {
        id
        sku
        tracked
        variant { id title price product { id title } }
        inventoryLevels(first: 50) {
          edges {
            node {
              id
              updatedAt
              location { id name }
              quantities(names: ["available","on_hand","committed","reserved","damaged","safety_stock","quality_control","incoming"]) {
                name
                quantity
                updatedAt
              }
            }
          }
        }
      }
    }
  }
}
"""

SHOP_INFO = "query { shop { name myshopifyDomain } }"

REGISTER_WEBHOOK = """
mutation RegisterWebhook($topic: WebhookSubscriptionTopic!, $sub: WebhookSubscriptionInput!) {
  webhookSubscriptionCreate(topic: $topic, webhookSubscription: $sub) {
    webhookSubscription { id topic uri }
    userErrors { field message }
  }
}
"""
