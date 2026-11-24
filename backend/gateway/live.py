"""Verification path for REAL providers (currently: Shopify, read-only).

The simulator path (gateway/interceptor.py) is untouched. This class reuses the
same ConsistencyEngine, CheckResult objects, EventLog and EvidenceNode tables,
so a live call is judged by the same rules and leaves the same audit trail.
"""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session

from domains.ecommerce import EcommerceDomain
from engine.claim_extractor import ClaimExtractor
from engine.consistency import ConsistencyEngine
from engine.schemas import CheckResult
from gateway.models import AgentIntent, AgentObservation, EventLog, EvidenceEdge, EvidenceNode, ShopifyWebhookEvent
from integrations.shopify import get_client
from integrations.shopify.config import load_settings
from integrations.shopify.errors import InventoryLookupError, ShopifyError
from integrations.shopify.inventory import (ON_HAND_COMPONENTS, fetch_inventory,
                                            flat_claim_fields, parse_iso, to_naive_utc)


class LiveShopifyHandler:
    provider = "shopify"
    # How long an ALLOWed check_reserve counts as a pending claim on the stock.
    INTENT_TTL_SECONDS = int(os.getenv("TOOLTRUTH_INTENT_TTL_SECONDS", "120"))

    def __init__(self, db: Session, client=None, settings=None):
        self.db = db
        self._client = client
        self.settings = settings or load_settings()
        self.engine = ConsistencyEngine(db)
        self.extractor = ClaimExtractor()
        self.domain = EcommerceDomain()  # used ONLY for its invariants; its fake stock is never read

    # ------------------------------------------------------------------ public
    def call(self, action: str, payload: dict | None, agent_id: str = "anonymous",
             context_snapshot: dict | None = None, session_id: str | None = None) -> dict:
        """`session_id` turns on agent memory: the gateway compares the live store with what it
        last showed this session, so the agent does not have to describe its own beliefs."""
        payload = dict(payload or {})
        context = dict(context_snapshot or {})
        schema = self.engine.check_live_schema(action, payload)
        if not schema.passed:
            out = self._finish(action, payload, agent_id, [schema], {"error": "schema_error"}, None, [], [])
            return self._with_agent_feedback(out, action, payload, None, None, [])

        try:
            obs = fetch_inventory(self.client, payload["sku"], payload.get("location_id"),
                                  self.settings.default_location_id)
        except InventoryLookupError as exc:
            checks = [schema, CheckResult(name="tool_result", passed=False, reason=exc.message)]
            out = self._finish(action, payload, agent_id, checks, {"error": exc.code, **exc.details}, None, [], [])
            return self._with_agent_feedback(out, action, payload, None, None, [])
        except ShopifyError as exc:
            checks = [schema, CheckResult(name="source_available", passed=False,
                                          reason=f"Cannot verify: {exc}")]
            out = self._finish(action, payload, agent_id, checks, {"error": "source_unavailable"}, None, [], [])
            return self._with_agent_feedback(out, action, payload, None, None, [])

        you_saw = self._last_seen(session_id, obs["entity_id"]) if session_id else None
        changed_for_agent = self._diff(you_saw, obs)

        flat = flat_claim_fields(obs)
        new_claims = [{"field": k, "value": v} for k, v in flat.items()
                      if k not in ("as_of_timestamp", "sku")]
        max_age = payload.get("max_age_seconds") or 300
        checks = [
            schema,
            self.engine.check_staleness(obs["fetched_at"], max_age),
            self._check_source_consistency(obs["quantities"]),
            self.engine.check_invariants(self.domain, {
                "quantity_available": obs["quantities"]["available"], "price": obs.get("price") or 0}),
            self._belief_wording(self.engine.check_contradictions(
                context, new_claims, source="shopify (live store)", timestamp=obs["fetched_at"])),
        ]
        external = self._check_changed_since(obs, context.get("observed_at"))
        if external is not None:
            checks.append(external)
        if payload.get("max_unit_price") is not None:
            checks.append(self._check_price_limit(payload["max_unit_price"], obs))
        if action == "check_reserve":
            checks.append(self._check_agent_view(you_saw, obs))
            checks.append(self._check_sufficient_stock(payload["quantity"], obs))
            if session_id:
                checks.append(self._check_race(session_id, payload["quantity"], obs))
            if payload.get("budget_limit") is not None:
                checks.append(self._check_budget(payload["quantity"], payload["budget_limit"], obs))

        evidence, changes = self._record_evidence(obs, flat)
        if session_id:
            # The agent is about to receive `obs`, so that becomes its latest view.
            self._remember(session_id, agent_id, obs)
        out = self._finish(action, payload, agent_id, checks, obs, obs, evidence, changes)
        if action == "check_reserve" and session_id and out["decision"] == "allow":
            self._claim(session_id, agent_id, payload["quantity"], obs)
        return self._with_agent_feedback(out, action, payload, obs, you_saw, changed_for_agent)

    # ------------------------------------------------------- race detection
    @staticmethod
    def _utcnow() -> datetime:
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def _check_race(self, session_id: str, quantity: int, obs: dict) -> CheckResult:
        """Would this request, together with claims other agents were just cleared for, oversell?"""
        now, available = self._utcnow(), obs["quantities"]["available"]
        others = (self.db.query(AgentIntent)
                  .filter(AgentIntent.entity_id == obs["entity_id"], AgentIntent.session_id != session_id,
                          AgentIntent.expires_at > now)
                  .order_by(AgentIntent.created_at.asc()).all())
        claimed = sum(i.quantity for i in others)
        if not others or claimed + quantity <= available:
            note = f"{claimed} unit(s) pending for other agents; " if others else ""
            return CheckResult(name="race_condition", passed=True,
                               reason=f"{note}no competing claim would oversell the {available} available.")
        first = others[0]
        evidence = [{"claim": f"pending_claim={i.quantity}", "source": f"agent session {i.session_id[-8:]}",
                     "timestamp": i.created_at.isoformat() + "Z"} for i in others]
        evidence.append({"claim": f"quantity_available={available}", "source": "shopify (live store)",
                         "timestamp": obs["fetched_at"]})
        evidence.append({"claim": f"requested={quantity}", "source": "this agent", "timestamp": obs["fetched_at"]})
        ago = int((now - first.created_at).total_seconds())
        return CheckResult(name="race_condition", passed=False,
                           reason=f"Race condition: {len(others)} other agent session(s) were cleared {ago}s ago "
                                  f"to take {claimed} of the {available} available; your {quantity} would "
                                  f"oversell by {claimed + quantity - available}.",
                           evidence=evidence)

    def _claim(self, session_id: str, agent_id: str, quantity: int, obs: dict) -> None:
        now = self._utcnow()
        # A session's newest clearance replaces its previous one for the same item.
        self.db.query(AgentIntent).filter(AgentIntent.session_id == session_id,
                                          AgentIntent.entity_id == obs["entity_id"]).delete(synchronize_session=False)
        self.db.add(AgentIntent(session_id=session_id, agent_id=agent_id, entity_id=obs["entity_id"],
                                quantity=quantity, available_at_check=obs["quantities"]["available"],
                                created_at=now, expires_at=now + timedelta(seconds=self.INTENT_TTL_SECONDS)))
        self.db.commit()

    # ------------------------------------------------------------ agent memory
    @staticmethod
    def _snapshot(obs: dict) -> dict:
        return {**obs["quantities"], "price": obs.get("price")}

    def _last_seen(self, session_id: str, entity_id: str) -> dict | None:
        row = (self.db.query(AgentObservation)
               .filter(AgentObservation.session_id == session_id, AgentObservation.entity_id == entity_id)
               .order_by(AgentObservation.id.desc()).first())
        if row is None:
            return None
        return {"values": json.loads(row.snapshot_json), "at": row.observed_at.isoformat() + "Z"}

    def _remember(self, session_id: str, agent_id: str, obs: dict) -> None:
        self.db.add(AgentObservation(
            session_id=session_id, agent_id=agent_id, entity_id=obs["entity_id"], provider="shopify",
            snapshot_json=json.dumps(self._snapshot(obs), sort_keys=True),
            observed_at=to_naive_utc(parse_iso(obs["fetched_at"]))))

    def _diff(self, you_saw: dict | None, obs: dict) -> list[dict]:
        if you_saw is None:
            return []
        now = self._snapshot(obs)
        return [{"field": k, "from": you_saw["values"].get(k), "to": v}
                for k, v in now.items() if you_saw["values"].get(k) != v]

    @staticmethod
    def _check_agent_view(you_saw: dict | None, obs: dict) -> CheckResult:
        """Are the stock and price the agent planned with still the ones that exist?"""
        now, price = obs["quantities"]["available"], obs.get("price")
        if you_saw is None:
            return CheckResult(name="freshness", passed=True,
                               reason=f"Agent had not looked at this item in this session; "
                                      f"decision uses the live values (available={now}, price={price}).")
        seen, seen_price = you_saw["values"].get("available"), you_saw["values"].get("price")
        drift = []
        if seen != now:
            drift.append(f"available was {seen}, now {now}")
        if seen_price != price:
            drift.append(f"price was {seen_price}, now {price}")
        if drift:
            return CheckResult(name="freshness", passed=False,
                               reason=f"Changed since the agent looked at {you_saw['at']}: {'; '.join(drift)}.")
        return CheckResult(name="freshness", passed=True,
                           reason=f"Agent's view (available={seen}, price={seen_price}) still matches the live store.")

    @staticmethod
    def _check_price_limit(limit: float, obs: dict) -> CheckResult:
        """The agent's per-unit price ceiling, judged against the LIVE price. Exceeding it is a hard stop."""
        price = obs.get("price")
        if price is None:
            return CheckResult(name="user_constraints", passed=False,
                               reason="Shopify returned no price for this item, so the price limit cannot be verified.")
        if price > limit:
            return CheckResult(name="price_limit", passed=False,
                               reason=f"Live price {price:g} is above the agent's price limit of {limit:g} per unit.")
        return CheckResult(name="price_limit", passed=True,
                           reason=f"Live price {price:g} is within the price limit of {limit:g} per unit.")

    def _check_budget(self, quantity: int, budget: float, obs: dict) -> CheckResult:
        """The customer's budget, judged against the LIVE price (reuses the domain's budget rule)."""
        price = obs.get("price")
        if price is None:
            return CheckResult(name="user_constraints", passed=False,
                               reason="Shopify returned no price for this item, so the budget cannot be verified.")
        rule = self.engine.check_user_constraints(
            self.domain, "check_reserve", {"price": price, "quantity": quantity, "budget_limit": budget})
        total = round(price * quantity, 2)
        if not rule.passed:
            return CheckResult(name="user_constraints", passed=False,
                               reason=f"Total {total:g} ({quantity} x {price:g}) exceeds the customer's budget of {budget:g}.")
        return CheckResult(name="user_constraints", passed=True,
                           reason=f"Total {total:g} ({quantity} x {price:g}) is within the budget of {budget:g}.")

    @staticmethod
    def _check_sufficient_stock(quantity: int, obs: dict) -> CheckResult:
        now = obs["quantities"]["available"]
        if quantity > now:
            return CheckResult(name="sufficient_stock", passed=False,
                               reason=f"Requested {quantity} but only {now} available.")
        return CheckResult(name="sufficient_stock", passed=True,
                           reason=f"{now} available covers the requested {quantity}.")

    @staticmethod
    def _next_step(out: dict, action: str, payload: dict, obs: dict | None) -> str:
        failed = {c["name"] for c in out["checks"] if not c["passed"]}
        now = obs["quantities"]["available"] if obs else None
        price = obs.get("price") if obs else None
        if out["decision"] == "allow":
            if action == "check_reserve":
                cost = f" for a total of {price * payload['quantity']:g}" if price is not None else ""
                return (f"Safe to reserve {payload['quantity']}{cost}: {now} available right now. "
                        f"(Live writes are not enabled yet; this was a pre-action check.)")
            return f"Plan with available={now} and price={price}."
        if "source_available" in failed:
            return "ToolTruth could not verify the live store. Do not act; try again later."
        if "schema" in failed:
            return f"Fix the request and call again: {out['reason']}"
        if "tool_result" in failed:
            return f"{out['reason']} Check the SKU (and location_id) before acting."
        if "price_limit" in failed:
            return (f"Do not buy: the live price {price:g} is above your limit of {payload['max_unit_price']:g} "
                    f"per unit. Tell the user, or look for another product.")
        if "sufficient_stock" in failed:
            return (f"Only {now} available but {payload['quantity']} requested. "
                    f"Reserve at most {now}, or ask the user how to proceed.")
        if "contradiction" in failed:
            return f"Your stated belief disagrees with the live store. Re-plan with available={now}."
        if "race_condition" in failed:
            race = next(c for c in out["checks"] if c["name"] == "race_condition")
            pending = sum(int(e["claim"].split("=")[1]) for e in race["evidence"] if e["claim"].startswith("pending_claim="))
            free = max(0, now - pending)
            return (f"Race condition: another agent is about to take {pending} of these {now} units. "
                    f"Do not proceed with {payload['quantity']}. Reserve at most {free}, wait for the other "
                    f"agent's claim to expire and check again, or ask the user.")
        if "user_constraints" in failed:
            budget = payload.get("budget_limit")
            if price is None:
                return "The price is unknown, so the budget or price limit cannot be checked. Ask the user before buying."
            affordable = min(int(budget // price), now) if price > 0 else now
            return (f"Over the customer's budget: {payload['quantity']} x {price:g} = "
                    f"{price * payload['quantity']:g} > {budget:g}. The budget covers at most {affordable}. "
                    f"Ask the user to raise the budget or buy fewer; do not buy without their approval.")
        if "freshness" in failed:
            return (f"Your information was out of date. The latest values (available={now}, price={price}) "
                    f"are in 'now' and are remembered as your view; re-plan with them and call again "
                    f"if the plan still holds.")
        return f"Do not act yet: {out['reason']}"

    # The one-word category an agent should report to the user, most fundamental first.
    PROBLEMS = [("schema", "invalid_request"), ("source_available", "source_unavailable"),
                ("tool_result", "unknown_or_untracked_item"), ("price_limit", "price_limit_exceeded"),
                ("sufficient_stock", "insufficient_stock"), ("race_condition", "race_condition"),
                ("contradiction", "contradiction"), ("user_constraints", "over_budget"),
                ("freshness", "stale_information"), ("source_consistency", "inconsistent_source_data"),
                ("invariants", "invariant_violation")]

    @classmethod
    def _problem(cls, out) -> str | None:
        if out["decision"] == "allow":
            return None
        failed = {c["name"] for c in out["checks"] if not c["passed"]}
        return next((label for name, label in cls.PROBLEMS if name in failed), "unverified")

    def _with_agent_feedback(self, out, action, payload, obs, you_saw, changed) -> dict:
        """The part of the answer written for an AI agent: what it saw, what is true now, what to do."""
        now = None
        if obs is not None:
            now = {"available": obs["quantities"]["available"], "on_hand": obs["quantities"].get("on_hand"),
                   "price": obs.get("price"),
                   "location": obs.get("location_name"), "product": obs.get("product_title"),
                   "read_at": obs["fetched_at"], "shopify_last_changed": obs["source_updated_at"]}
        out["agent_feedback"] = {
            "decision": out["decision"], "problem": self._problem(out), "why": out["reason"], "sku": payload.get("sku"),
            "you_saw": ({"available": you_saw["values"].get("available"), "price": you_saw["values"].get("price"),
                         "at": you_saw["at"]} if you_saw else None),
            "now": now, "changed_since_you_looked": changed,
            "next_step": self._next_step(out, action, payload, obs),
        }
        return out

    # ----------------------------------------------------------------- helpers
    @property
    def client(self):
        return self._client or get_client()

    @staticmethod
    def _belief_wording(check: CheckResult) -> CheckResult:
        """On the live path the 'old' value is the agent's belief, not an earlier store value,
        so say that instead of 'changed from X to Y'."""
        if check.passed or not check.evidence:
            return check
        def tidy(value: str) -> str:          # "999.0" -> "999", "12.50" stays "12.5"
            try:
                return f"{float(value):g}"
            except ValueError:
                return value
        believed, live = check.evidence[0::2], check.evidence[1::2]
        parts = []
        for b, l in zip(believed, live):
            field, b_val = b["claim"].split("=", 1)
            b_val, l_val = tidy(b_val), tidy(l["claim"].split("=", 1)[1])
            if field == "quantity_available":
                parts.append(f"The agent believed {b_val} available; the live store has {l_val}.")
            elif field == "price":
                parts.append(f"The agent believed the price was {b_val}; the live store's price is {l_val}.")
            else:
                parts.append(f"The agent believed {field} = {b_val}; the live store has {l_val}.")
        return check.model_copy(update={"reason": " ".join(parts)})

    @staticmethod
    def _check_source_consistency(q: dict) -> CheckResult:
        if "on_hand" not in q or any(n not in q for n in ON_HAND_COMPONENTS):
            return CheckResult(name="source_consistency", passed=True,
                               reason="Not every quantity state was returned; sum rule skipped.")
        total = sum(q[n] for n in ON_HAND_COMPONENTS)
        if total != q["on_hand"]:
            return CheckResult(name="source_consistency", passed=False,
                               reason=f"Shopify's own numbers disagree: on_hand={q['on_hand']} "
                                      f"but its components add up to {total}.")
        return CheckResult(name="source_consistency", passed=True,
                           reason="on_hand equals the sum of its components.")

    def _check_changed_since(self, obs: dict, observed_at_raw) -> CheckResult | None:
        """If the agent says 'I looked at time T', has anything changed after T?"""
        if observed_at_raw in (None, ""):
            return None
        observed = parse_iso(observed_at_raw)
        if observed is None:
            return CheckResult(name="freshness", passed=False,
                               reason="observed_at is not a valid ISO-8601 timestamp.")
        changed_at = parse_iso(obs["source_updated_at"])
        if changed_at and changed_at > observed:
            return CheckResult(name="freshness", passed=False,
                               reason=f"Shopify changed this quantity at {changed_at.isoformat()}, "
                                      f"after the agent's snapshot ({observed.isoformat()}).")
        hit = self.db.query(ShopifyWebhookEvent).filter(
            ShopifyWebhookEvent.inventory_item_id == obs["inventory_item_numeric_id"],
            ShopifyWebhookEvent.location_id == obs["location_numeric_id"],
            ShopifyWebhookEvent.status == "processed",
            ShopifyWebhookEvent.triggered_at > to_naive_utc(observed),
        ).first()
        if hit:
            return CheckResult(name="freshness", passed=False,
                               reason=f"A Shopify webhook reported a change at {hit.triggered_at.isoformat()}Z, "
                                      f"after the agent's snapshot ({observed.isoformat()}).")
        return CheckResult(name="freshness", passed=True, reason="No change since the agent's snapshot.")

    def _record_evidence(self, obs: dict, flat: dict):
        entity_id = obs["entity_id"]
        rows = (self.db.query(EvidenceNode)
                .filter(EvidenceNode.entity_id == entity_id, EvidenceNode.provider == "shopify")
                .order_by(EvidenceNode.id.desc()).limit(300).all())
        latest = {}
        for r in rows:
            latest.setdefault(r.claim.split("=", 1)[0], r)

        fetched = parse_iso(obs["fetched_at"])
        source_updated = to_naive_utc(parse_iso(obs["source_updated_at"]))
        evidence, changes = [], []
        for c in self.extractor.extract(flat, source="shopify"):
            node = EvidenceNode(
                node_type="claim", entity_id=entity_id, claim=c["claim"], source="shopify",
                confidence=str(c["confidence"]), schema_version="1.0",
                timestamp=to_naive_utc(fetched), provider="shopify",
                resource_id=obs["inventory_item_numeric_id"], location_id=obs["location_numeric_id"],
                source_updated_at=source_updated, fetched_at=to_naive_utc(fetched))
            self.db.add(node)
            self.db.flush()
            before = latest.get(c["field"])
            if before is not None:
                self.db.add(EvidenceEdge(from_node_id=before.id, to_node_id=node.id, relation_type="supercedes"))
                if before.claim != c["claim"]:
                    changes.append({"field": c["field"], "from": before.claim.split("=", 1)[1],
                                    "to": str(c["value"])})
            evidence.append({
                "id": node.id, "claim": node.claim, "source": node.source,
                "timestamp": node.timestamp.isoformat(), "confidence": node.confidence,
                "provider": "shopify", "location_id": node.location_id,
                "source_updated_at": source_updated.isoformat() if source_updated else None,
                "fetched_at": node.fetched_at.isoformat()})
        return evidence, changes

    @staticmethod
    def _fault_type(checks, result_data):
        failed = [c for c in checks if not c.passed]
        if not failed:
            return None
        names = {c.name for c in failed}
        for name, fault in (("freshness", "stale_fact"), ("contradiction", "contradiction"),
                            ("invariants", "invariant_violation"),
                            ("source_consistency", "source_inconsistent"),
                            ("source_available", "source_unavailable")):
            if name in names:
                return fault
        if "tool_result" in names:
            return result_data.get("error", "tool_error")
        return failed[0].name

    def _finish(self, action, payload, agent_id, checks, result_data, obs, evidence, changes) -> dict:
        decision = self.engine.produce_decision(checks)
        failed = [c for c in checks if not c.passed]
        reason = failed[0].reason if failed else "All consistency checks passed."
        allowed = decision == "allow"
        fault_type = self._fault_type(checks, result_data)
        data = dict(result_data)
        entity_id = data.get("entity_id")
        state = None
        if obs is not None:
            state = "in_stock" if obs["quantities"]["available"] > 0 else "out_of_stock"
        self.db.add(EventLog(
            domain="ecommerce", action=action,
            payload_json=json.dumps({"provider": "shopify", **payload}, sort_keys=True, default=str),
            result_json=json.dumps(data, default=str), agent_id=agent_id,
            status="allowed" if allowed else "blocked", reason=reason, dependencies_json="[]"))
        self.db.commit()
        version = None
        if obs is not None:
            canonical = json.dumps(obs["quantities"], sort_keys=True, separators=(",", ":"))
            version = hashlib.sha256(canonical.encode()).hexdigest()[:12]
        return {
            "provider": "shopify", "allowed": allowed, "decision": decision, "result": data,
            "reason": reason, "fault_type": fault_type, "entity_id": entity_id,
            "evidence_trail": evidence, "checks": [c.model_dump() for c in checks],
            "changes_since_last_observation": changes,
            "source_updated_at": obs["source_updated_at"] if obs else None,
            "fetched_at": obs["fetched_at"] if obs else None,
            "pre_state": state, "post_state": state,
            "state_version_before": version, "state_version_after": version,
        }
