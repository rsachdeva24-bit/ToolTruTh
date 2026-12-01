"""Read-only live Shopify lifecycle verification. Never sends mutations."""
import re
from datetime import datetime, timezone
from integrations.shopify import get_client
from integrations.shopify.errors import ShopifyError

QUERY = """query ToolTruthOrderTransition($id: ID!) {
  order(id: $id) { id name cancelledAt updatedAt displayFulfillmentStatus }
}"""

def check_order_transition(payload, client=None):
    order_id = str(payload.get("order_id", "")).strip()
    transition = payload.get("transition", "fulfill")
    result = {"provider": "shopify", "action": "check_order_transition", "allowed": False,
              "decision": "request_more_evidence", "problem": "unverified_state", "checks": [],
              "read_only": True, "changed": False}
    def finish(decision, problem, reason, check="legal_state_transition"):
        result.update(decision=decision, allowed=decision == "allow", problem=problem,
                      reason=reason, why=reason, next_step="Do not fulfill or change the order. Review the live state.")
        result["checks"] = [{"name": check, "passed": False, "reason": reason}]
        result["agent_feedback"] = {"decision": decision, "problem": problem, "why": reason,
            "next_step": result["next_step"], "now": result.get("result"),
            "read_only": True, "changed": False}
        return result
    if transition != "fulfill" or not re.fullmatch(r"(?:gid://shopify/Order/)?[1-9][0-9]*", order_id):
        return finish("block", "invalid_request", "Use a numeric Shopify order ID (or Order GID) and transition='fulfill'. An order name such as #1001 is not its ID.", "schema")
    gid = order_id if order_id.startswith("gid:") else "gid://shopify/Order/" + order_id
    result["entity_id"] = gid
    try:
        data = (client or get_client()).graphql(QUERY, {"id": gid})
    except ShopifyError:
        return finish("request_more_evidence", "source_unavailable", "Cannot read the live Shopify order. Check read_orders access and the store connection.", "source_available")
    order = data.get("order")
    if not isinstance(order, dict) or order.get("id") != gid or "cancelledAt" not in order:
        return finish("request_more_evidence", "unverified_state", "Shopify did not return a verifiable order. Check the order ID and read_orders access.", "source_available")
    now = datetime.now(timezone.utc).isoformat()
    result["result"] = order
    result["evidence_trail"] = [{"claim": f"{field}={order.get(field)}", "source": "shopify live order query",
        "confidence": "1.0", "timestamp": now} for field in ("id", "cancelledAt", "displayFulfillmentStatus", "updatedAt")]
    if order.get("cancelledAt"):
        return finish("block", "invalid_state_transition", f"Order {order.get('name') or gid} is cancelled. Transition Cancelled → Fulfilled is not permitted.")
    if order.get("displayFulfillmentStatus") == "FULFILLED":
        return finish("block", "invalid_state_transition", "The order is already fulfilled; a second fulfillment transition is not permitted.")
    return finish("request_more_evidence", "fulfillment_eligibility_unverified", "The order is not cancelled, but fulfillment-order eligibility and remaining quantities have not been verified. No fulfillment is authorized.")
