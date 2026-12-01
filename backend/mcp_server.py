"""ToolTruth as an MCP server: the tools an AI agent sees are served by the gateway.

Every tool call goes through the running ToolTruth API (POST /gateway/call), so the same
ConsistencyEngine, admin auth, EventLog and evidence trail apply to agent traffic.
One server process = one agent session, so the gateway remembers what this agent was shown.

Run (stdio, for Claude Code / Claude Desktop / any MCP client):
    backend/.venv/bin/python backend/mcp_server.py

Environment (read from backend/.env if present):
    TOOLTRUTH_API_URL      default http://127.0.0.1:8000
    TOOLTRUTH_USERNAME     default ADMIN_USERNAME
    TOOLTRUTH_PASSWORD     default ADMIN_PASSWORD
    TOOLTRUTH_AGENT_ID     default mcp-agent
    TOOLTRUTH_SESSION_ID   default a new random id per process
"""
import os
import uuid
import warnings
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

# Harmless pydantic-settings notice raised while the MCP SDK imports; it would only confuse users.
warnings.filterwarnings("ignore", message="Field 'lifespan' has an incomplete definition")

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")


class GatewayClient:
    """Calls the ToolTruth HTTP gateway on behalf of one agent session."""

    def __init__(self, http: httpx.Client | None = None, username: str | None = None,
                 password: str | None = None, agent_id: str | None = None, session_id: str | None = None):
        self.http = http or httpx.Client(base_url=os.getenv("TOOLTRUTH_API_URL", "http://127.0.0.1:8000"),
                                         timeout=20.0)
        self.username = username or os.getenv("TOOLTRUTH_USERNAME") or os.getenv("ADMIN_USERNAME", "admin")
        self.password = password or os.getenv("TOOLTRUTH_PASSWORD") or os.getenv("ADMIN_PASSWORD", "")
        self.agent_id = agent_id or os.getenv("TOOLTRUTH_AGENT_ID", "mcp-agent")
        self.session_id = session_id or os.getenv("TOOLTRUTH_SESSION_ID") or f"mcp-{uuid.uuid4().hex[:12]}"
        self._token: str | None = None

    def _login(self) -> None:
        r = self.http.post("/auth/login", json={"username": self.username, "password": self.password})
        if r.status_code != 200:
            raise RuntimeError(f"ToolTruth login failed (HTTP {r.status_code}). Check TOOLTRUTH_USERNAME/PASSWORD.")
        data = r.json()
        token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise RuntimeError("ToolTruth login returned an invalid response.")
        self._token = token

    def call(self, action: str, payload: dict, *, domain: str = "ecommerce", provider: str = "shopify") -> dict:
        body = {"domain": domain, "provider": provider, "action": action, "payload": payload,
                "agent_id": self.agent_id, "session_id": self.session_id}
        try:
            for attempt in (1, 2):
                if self._token is None:
                    self._login()
                r = self.http.post("/gateway/call", json=body, headers={"Authorization": f"Bearer {self._token}"})
                if r.status_code == 401 and attempt == 1:      # token expired: log in again once
                    self._token = None
                    continue
                break
            if r.status_code != 200:
                return self._unverified(f"ToolTruth gateway answered HTTP {r.status_code}: {r.text[:200]}")
            out = r.json()
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            return self._unverified(f"ToolTruth gateway unreachable: {exc}")
        feedback = out.get("agent_feedback") if isinstance(out, dict) else None
        if (not isinstance(feedback, dict)
                or not isinstance(feedback.get("decision"), str)
                or feedback.get("decision") not in {"allow", "block", "request_more_evidence"}
                or not all(isinstance(feedback.get(key), str) and feedback[key]
                           for key in ("why", "next_step"))):
            return self._unverified("ToolTruth gateway returned an incomplete or invalid verification response.")
        feedback = dict(feedback)
        feedback["evidence_entity"] = out.get("entity_id")
        return feedback

    def fork_session(self, agent_id: str, session_id: str):
        """Independent memory and claims over the same thread-safe HTTP transport."""
        child = GatewayClient(http=self.http, username=self.username, password=self.password,
                              agent_id=agent_id, session_id=session_id)
        child._token = self._token
        return child

    @staticmethod
    def _unverified(why: str) -> dict:
        return {"decision": "request_more_evidence", "why": why,
                "next_step": "ToolTruth could not verify this. Do not act; tell the user the gateway is unavailable."}


def run_room_race_demo(gateway, room_id, arrival, departure, quantity_a=7, quantity_b=7, adults=2):
    """Submit genuine concurrent checks through the gateway, never provider booking writes."""
    from gateway.beds24 import Stay
    from pydantic import ValidationError
    plan = {"room_id": room_id, "arrival": arrival, "departure": departure, "adults": adults}
    try:
        for quantity in (quantity_a, quantity_b):
            Stay.model_validate({**plan, "quantity": quantity})
    except ValidationError:
        return {"status": "invalid_request", "race_detected": False,
                "why": "Use valid future stay dates, a positive room ID and 1–100 rooms per agent."}
    run_id = "chat-race-" + uuid.uuid4().hex
    agents = [gateway.fork_session("race-demo-agent-" + label, run_id + "-" + label)
              for label in ("A", "B")]
    quantities = [quantity_a, quantity_b]
    result = {"run_id": run_id, "status": "unverified", "race_detected": False,
              "scope": "ToolTruth pending claims only; no Beds24 bookings or inventory changes.",
              "agents": []}
    def invoke(index, action, payload):
        return agents[index].call(action, payload, domain="travel", provider="beds24")
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            reads = list(pool.map(lambda i: invoke(i, "get_inventory", plan), range(2)))
            result["agents"] = [{"agent": label, "session_id": agents[i].session_id,
                                 "quantity": quantities[i], "inventory_read": reads[i]}
                                for i, label in enumerate(("A", "B"))]
            if all(read.get("decision") == "allow" for read in reads):
                checks = list(pool.map(lambda i: invoke(i, "check_booking",
                    {**plan, "quantity": quantities[i]}), range(2)))
                for i, check in enumerate(checks):
                    result["agents"][i]["booking_check"] = check
                result["race_detected"] = any(check.get("decision") == "block" and
                    check.get("problem") == "race_condition" for check in checks)
                result["status"] = "race_detected" if result["race_detected"] else "no_race_demonstrated"
            else:
                result["why"] = "Both inventory reads must be verified before competing checks run."
    except Exception as exc:
        result["status"] = "unverified"
        result["why"] = "Race demo could not complete: " + type(exc).__name__
    finally:
        # Clean both sessions even after partial/ambiguous failures; never touch the caller's claim.
        releases = []
        for i in range(2):
            try:
                releases.append(invoke(i, "release_claim", {"room_id": room_id}))
            except Exception:
                releases.append({"decision": "request_more_evidence", "why": "Release unavailable."})
        result["cleanup"] = {"released": all(r.get("decision") == "allow" for r in releases),
                             "results": releases,
                             "note": "Unreleased pending claims expire after 120 seconds."}
    return result


def build_server(gateway: GatewayClient | None = None):
    from mcp.server.fastmcp import FastMCP

    gw = gateway or GatewayClient()
    mcp = FastMCP("ToolTruth", instructions=(
        "ToolTruth verifies LIVE Shopify stock and Beds24 room availability. "
        "For a two-agent Beds24 race demonstration, use demo_room_race; it creates independent "
        "sessions, submits concurrent checks, and releases its demo claims. No rooms are booked. "
        "For an explicit request to reserve/order stock use create_shopify_order; for an explicit "
        "hotel booking use create_room_booking. These create real provider records after checks. "
        "Reads and check tools do not create records. Ask for an exact quantity and missing guest "
        "details. Reuse the same request_id on retries and check uncertain outcomes with "
        "get_creation_status. Never treat an advisory ALLOW as a completed order or booking. "
        "Before any stock-changing action, call check_reserve. Obey the returned 'decision': "
        "'allow' = go ahead; 'block' = do not do it; 'request_more_evidence' = your information was "
        "outdated or unverifiable, so re-plan using 'now' and follow 'next_step'. "
        "When the decision is not 'allow', tell the user the 'problem' (e.g. stale_information, "
        "race_condition, over_budget) and quote 'why' so they see exactly why ToolTruth stopped it."))

    @mcp.tool()
    def check_order_transition(order_id: str, transition: str = "fulfill") -> dict:
        """Read the LIVE Shopify order to check an attempted fulfillment transition.
        Use the numeric order ID from its admin URL or gid://shopify/Order/...,
        not the displayed order name (#1001). A cancelled/already fulfilled order
        is blocked with problem=invalid_state_transition. Other orders require
        further fulfillment eligibility evidence. This tool NEVER changes orders.
        Show the returned decision, problem and why; never invent a live status.
        """
        return gw.call("check_order_transition", {"order_id": order_id, "transition": transition})

    @mcp.tool()
    def get_stock(sku: str, location_id: str | None = None) -> dict:
        """Read the live stock of a product (by SKU, e.g. "TT-001") from the Shopify store, verified by
        ToolTruth. Returns 'now' (live values), 'you_saw' (what you were shown last time in this
        session) and 'changed_since_you_looked'. Pass location_id only if asked to pick a location."""
        payload = {"sku": sku}
        if location_id:
            payload["location_id"] = location_id
        return gw.call("get_inventory", payload)

    @mcp.tool()
    def check_reserve(sku: str, quantity: int, budget: float | None = None,
                      max_unit_price: float | None = None, location_id: str | None = None) -> dict:
        """Pre-action check: ask ToolTruth whether reserving `quantity` units of `sku` is safe RIGHT NOW.
        ToolTruth re-reads the live store (stock AND price), compares it with what you last saw, and
        returns decision allow / block / request_more_evidence with 'next_step'.
        Pass `budget` whenever the customer stated a maximum total spend (e.g. "under 2000"); it is
        checked against the LIVE price x quantity. Pass `max_unit_price` whenever the customer set a
        per-item price ceiling (e.g. "don't pay more than 1000 each"); a higher live price is BLOCKED.
        Always call this before promising or reserving
        stock, and follow 'next_step' if the decision is not 'allow'."""
        payload = {"sku": sku, "quantity": quantity}
        if budget is not None:
            payload["budget_limit"] = budget
        if max_unit_price is not None:
            payload["max_unit_price"] = max_unit_price
        if location_id:
            payload["location_id"] = location_id
        return gw.call("check_reserve", payload)

    @mcp.tool()
    def get_room_inventory(room_id: int, arrival: str, departure: str, adults: int = 2) -> dict:
        """Read live Beds24 room quotes and nightly room availability. Departure is checkout.
        adults is the number of adults per room. Does not reserve or book rooms."""
        return gw.call("get_inventory", {"room_id": room_id, "arrival": arrival,
            "departure": departure, "adults": adults}, domain="travel", provider="beds24")

    @mcp.tool()
    def check_room_booking(room_id: int, arrival: str, departure: str, quantity: int = 1,
                           adults: int = 2, budget_limit: str | None = None, currency: str | None = None) -> dict:
        """Refresh Beds24 before proposing a room booking. quantity is rooms requested;
        adults is guests per room. Pass the user's total budget and currency. Obey the
        decision/next_step. An allow records a 120-second ToolTruth pending claim shared with
        other agent sessions. It does not reserve Beds24 rooms. Release abandoned plans."""
        payload = {"room_id": room_id, "arrival": arrival, "departure": departure,
                   "quantity": quantity, "adults": adults}
        if budget_limit is not None: payload["budget_limit"] = budget_limit
        if currency is not None: payload["currency"] = currency
        return gw.call("check_booking", payload, domain="travel", provider="beds24")

    @mcp.tool()
    def release_room_claim(room_id: int) -> dict:
        """Release this agent session's pending ToolTruth room claim when abandoning a plan.
        Does not cancel or change any actual Beds24 bookings."""
        return gw.call("release_claim", {"room_id":room_id}, domain="travel", provider="beds24")

    @mcp.tool()
    def demo_room_race(room_id: int, arrival: str, departure: str,
                       quantity_a: int = 7, quantity_b: int = 7, adults: int = 2) -> dict:
        """Demonstrate a real two-session race in chat using LIVE Beds24 availability.
        Both agents read inventory before their booking checks run concurrently. With 10
        rooms available and 7 requested by each, expect one allow and one race_condition
        block; either agent may win. Returns actual decisions, reasons and evidence.
        Availability changes or existing claims can change results; never invent a winner.
        Automatically releases only this demo's pending claims. No actual rooms are booked.
        Departure is checkout; adults is per room. No budget constraint is used."""
        return run_room_race_demo(gw, room_id, arrival, departure, quantity_a, quantity_b, adults)

    @mcp.tool()
    def create_shopify_order(sku: str, quantity: int, request_id: str,
                             email: str | None = None, budget: str | None = None,
                             currency: str | None = None, max_unit_price: str | None = None) -> dict:
        """Reserve an EXACT number of units by creating a REAL unpaid order in Shopify Orders.
        Use only when the user asks to reserve/order, never for a stock question or race demo.
        Ask for an exact quantity if the user says a range such as 2–3. Checks live stock,
        price, budget and competing claims before writing; rejects unavailable stock.
        No payment is captured and nothing is fulfilled. Shopify inventory is committed.
        Generate one unique request_id (8–100 letters/digits/hyphens/underscores, e.g. UUID)
        per intended order and REUSE it on retries. Never generate a new ID after an uncertain
        response; use get_creation_status. Only claim success when created=true with an order ID.
        Requires Shopify write_orders, overselling disabled and a single stocked location.
        Budget checks cover product subtotal; shipping/tax checkout is not implemented.
        Pass the user's total budget, currency and unit-price limit when provided."""
        payload = {"sku": sku, "quantity": quantity, "request_id": request_id}
        for name, value in (("email", email), ("budget_limit", budget), ("currency", currency), ("max_unit_price", max_unit_price)):
            if value is not None: payload[name] = value
        return gw.call("create_order", payload, domain="ecommerce", provider="shopify")

    @mcp.tool()
    def create_room_booking(room_id: int, arrival: str, departure: str, quantity: int,
                            first_name: str, last_name: str, email: str, request_id: str,
                            adults: int = 2, budget_limit: str | None = None,
                            currency: str | None = None) -> dict:
        """Create a REAL confirmed booking in Beds24 after live room/price/claim verification.
        Only use when the user asks to book, never for advisory checks or demonstrations.
        Ask for missing dates, exact rooms requested and guest name/email; never invent them.
        adults is adults PER ROOM; departure is checkout. No payment is collected.
        The booking appears in Beds24 and consumes availability; channels may synchronize.
        Generate one unique request_id per intended booking and REUSE it on retries.
        After an uncertain outcome, use get_creation_status; NEVER submit under a new ID.
        Only report success when created=true and a booking ID is returned.
        Requires bookings write plus personal/financial booking scopes for the property."""
        payload = {"room_id": room_id, "arrival": arrival, "departure": departure,
                   "quantity": quantity, "adults": adults, "first_name": first_name,
                   "last_name": last_name, "email": email, "request_id": request_id}
        if budget_limit is not None: payload["budget_limit"] = budget_limit
        if currency is not None: payload["currency"] = currency
        return gw.call("create_booking", payload, domain="travel", provider="beds24")

    @mcp.tool()
    def get_creation_status(provider: str, request_id: str) -> dict:
        """Read creation status; for an uncertain Shopify order, also look up the exact request reference.
        provider must be shopify or beds24. Reconciles a matching existing order without creating or retrying anything. A processing
        or unknown result requires checking the provider dashboard before any new request."""
        if provider not in ("shopify", "beds24"):
            return GatewayClient._unverified("Choose provider shopify or beds24.")
        return gw.call("get_write_status", {"request_id": request_id},
                       domain="ecommerce" if provider == "shopify" else "travel", provider=provider)

    return mcp


if __name__ == "__main__":
    build_server().run()
