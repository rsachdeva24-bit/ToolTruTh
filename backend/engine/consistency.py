import json
import re
from datetime import datetime, timedelta, timezone
from typing import Literal
from .schemas import ConsistencyReport, CheckResult

# Input rules for live (Shopify) calls. SKUs go into a search string, so keep them strict.
SKU_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,63}$")
LOCATION_PATTERN = re.compile(r"^(gid://shopify/Location/)?\d{1,20}$")
# Live actions an agent may send. check_reserve is a pre-action check only: it never writes.
LIVE_ACTIONS = {"get_inventory": ["sku"], "check_reserve": ["sku", "quantity"]}


class ConsistencyEngine:
    def __init__(self, db=None, duplicate_window_seconds=60):
        self.db = db
        self.duplicate_window_seconds = duplicate_window_seconds

    def check_schema(self, domain, action, payload):
        required = {
            "ecommerce": {
                "reserve": ["product_id", "quantity"], "sell": ["product_id"], "return": ["product_id"],
                "get_inventory": ["product_id"],
            },
            "devops": {
                "deploy": ["environment"], "get_issue": ["issue_id"], "start": ["issue_id"],
                "close_issue": ["issue_id"], "review": ["issue_id"], "merge": ["issue_id"], "reopen": ["issue_id"],
            },
            "travel": {
                "hold": ["seat_id"], "confirm": ["booking_id"], "get_availability": ["seat_id"],
                "cancel": ["booking_id"], "check_in": ["booking_id"], "board": ["booking_id"],
            },
        }.get(domain, {})
        if action not in required:
            return CheckResult(name="schema", passed=False, reason=f"Unknown action '{action}' for {domain}.")
        missing = [k for k in required[action] if k not in payload]
        if missing:
            return CheckResult(name="schema", passed=False, reason=f"Missing fields: {', '.join(missing)}.")
        if domain == "ecommerce" and action == "reserve":
            quantity = payload.get("quantity")
            if not isinstance(quantity, (int, float)) or isinstance(quantity, bool) or quantity <= 0:
                return CheckResult(name="schema", passed=False, reason=f"quantity must be > 0 for reserve, got {quantity}.")
        return CheckResult(name="schema", passed=True, reason="Schema valid.")

    def check_live_schema(self, action, payload):
        """Schema check for provider='shopify'. Same CheckResult name as the simulator's."""
        if action not in LIVE_ACTIONS:
            return CheckResult(name="schema", passed=False,
                               reason=f"Action '{action}' is not enabled for provider 'shopify' "
                                      f"(read-only release; supported: {', '.join(sorted(LIVE_ACTIONS))}).")
        missing = [k for k in LIVE_ACTIONS[action] if payload.get(k) in (None, "")]
        if missing:
            return CheckResult(name="schema", passed=False, reason=f"Missing fields: {', '.join(missing)}.")
        sku = payload.get("sku")
        if not isinstance(sku, str) or not SKU_PATTERN.fullmatch(sku):
            return CheckResult(name="schema", passed=False,
                               reason="sku must be 1-64 characters: letters, digits, '.', '_' or '-'.")
        loc = payload.get("location_id")
        if loc not in (None, "") and not LOCATION_PATTERN.fullmatch(str(loc)):
            return CheckResult(name="schema", passed=False,
                               reason="location_id must be a number or a Shopify Location ID.")
        qty = payload.get("quantity")
        if "quantity" in LIVE_ACTIONS[action] and (isinstance(qty, bool) or not isinstance(qty, int)
                                                   or not 1 <= qty <= 100000):
            return CheckResult(name="schema", passed=False,
                               reason="quantity must be a whole number between 1 and 100000.")
        for money in ("budget_limit", "max_unit_price"):
            value = payload.get(money)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                      or not 0 < value <= 1_000_000_000):
                return CheckResult(name="schema", passed=False,
                                   reason=f"{money} must be a positive number.")
        age = payload.get("max_age_seconds")
        if age is not None and (isinstance(age, bool) or not isinstance(age, int) or not 1 <= age <= 86400):
            return CheckResult(name="schema", passed=False,
                               reason="max_age_seconds must be a whole number between 1 and 86400.")
        return CheckResult(name="schema", passed=True, reason="Schema valid.")

    def check_state(self, domain, entity_state, target_state, action):
        state_evidence = [{"claim": f"state={entity_state}", "source": "simulator"}]
        transition = domain.transition_for(action, entity_state)
        if transition is None:
            if any(t.action == action for t in domain.transitions):
                return CheckResult(name="state_transition", passed=False,
                                   reason=f"No legal transition from {entity_state} for {action}.",
                                   evidence=state_evidence)
            return CheckResult(name="state_transition", passed=True, reason="No state transition required.")
        if target_state is None and entity_state is not None:
            # The caller determined this call changes no state (e.g. a non-production deploy).
            return CheckResult(name="state_transition", passed=True,
                               reason=f"'{action}' leaves {entity_state} unchanged here; no transition required.")
        ok = domain.allowed_transition(entity_state, target_state, action)
        return CheckResult(name="state_transition", passed=ok,
                           reason="Legal state transition." if ok else
                           f"Illegal transition {entity_state} -> {target_state} for {action}.",
                           evidence=None if ok else state_evidence)

    def check_staleness(self, timestamp, max_age_seconds=300):
        try:
            parsed = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
            if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=timezone.utc)
            age = max(0, (datetime.now(timezone.utc) - parsed).total_seconds())
            ok = age <= max_age_seconds
            return CheckResult(name="freshness", passed=ok,
                               reason="Fresh enough." if ok else f"Fact is {int(age)}s old; limit is {max_age_seconds}s.")
        except Exception:
            return CheckResult(name="freshness", passed=False, reason="Invalid timestamp.")

    def check_contradictions(self, context, new_claims, source="simulator", timestamp=None):
        """`source`/`timestamp` describe where the current values came from (simulator or a live store)."""
        context = context or {}
        clashing = [c for c in new_claims if c.get("field") in context and context[c["field"]] != c["value"]]
        conflicts = [f"{c['field']} changed from {context[c['field']]} to {c['value']}" for c in clashing]
        evidence = [e for c in clashing for e in (
            {"claim": f"{c['field']}={context[c['field']]}", "source": "agent context / observation"},
            {"claim": f"{c['field']}={c['value']}", "source": source, "timestamp": timestamp})]
        return CheckResult(name="contradiction", passed=not conflicts,
                           reason="No contradiction detected." if not conflicts else "; ".join(conflicts),
                           evidence=evidence or None)

    BELIEF_META_FIELDS = {"observed_at", "budget_limit", "observed_price"}

    def check_stale_beliefs(self, context, new_claims, ttl_seconds, tool_timestamp=None, now=None):
        """The agent acts on values it observed at context['observed_at']. If that observation is
        older than the TTL *and* a value has changed since, the action rests on a false premise:
        a hard failure ('stale_price' when the price is involved). Returns (check or None, stale fields)."""
        raw = (context or {}).get("observed_at")
        if raw in (None, ""):
            return None, set()
        try:
            observed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if observed.tzinfo is None: observed = observed.replace(tzinfo=timezone.utc)
        except ValueError:
            return CheckResult(name="freshness", passed=False,
                               reason="observed_at is not a valid ISO-8601 timestamp."), set()
        age = max(0, ((now or datetime.now(timezone.utc)) - observed).total_seconds())
        current = {c["field"]: c["value"] for c in new_claims}
        drifted = [f for f in context if f not in self.BELIEF_META_FIELDS
                   and f in current and context[f] != current[f]]
        name = "stale_price" if "price" in drifted else "stale_belief"
        if age <= ttl_seconds or not drifted:
            note = "within" if age <= ttl_seconds else "older than"
            return CheckResult(name="stale_belief", passed=True,
                               reason=f"Agent's observation ({int(age)}s old, {note} the {ttl_seconds}s TTL) "
                                      f"still matches the current state."), set()
        parts = [f"{f}={context[f]} (now {current[f]})" for f in drifted]
        evidence = [e for f in drifted for e in (
            {"claim": f"{f}={context[f]}", "source": "agent observation", "timestamp": observed.isoformat()},
            {"claim": f"{f}={current[f]}", "source": "simulator", "timestamp": tool_timestamp})]
        return CheckResult(name=name, passed=False,
                           reason=f"Agent is acting on {', '.join(parts)} observed {int(age)}s ago; "
                                  f"the TTL is {ttl_seconds}s and the value has changed since.",
                           evidence=evidence), set(drifted)

    def check_historical_contradictions(self, historical_claims, new_claims):
        prior = {c.get("field"): c.get("value") for c in historical_claims
                 if c.get("field") and c.get("source") not in {"simulator", "prototype"}}
        conflicts = [f"{c['field']} changed from {prior[c['field']]} to {c['value']}"
                     for c in new_claims if c.get("field") in prior and prior[c['field']] != c["value"]]
        return CheckResult(name="contradiction", passed=not conflicts,
                           reason="No historical contradiction detected." if not conflicts else "; ".join(conflicts))

    def check_invariants(self, domain, context):
        failures = [reason for inv in domain.invariants
                    if inv.fact_type != "user_constraint"
                    for ok, reason in [inv.check(context)] if not ok]
        return CheckResult(name="invariants", passed=not failures,
                           reason="All domain facts and workflow rules hold." if not failures else "; ".join(failures))

    def check_user_constraints(self, domain, action, payload, agent_context=None):
        context = {**(agent_context or {}), **payload}
        # Add the observed price for e-commerce/travel when it is available in context.
        if "price" not in context and context.get("observed_price") is not None:
            context["price"] = context["observed_price"]
        failures = []
        for inv in domain.invariants:
            if inv.fact_type == "user_constraint":
                ok, reason = inv.check(context)
                if not ok:
                    failures.append(reason)
        return CheckResult(name="user_constraints", passed=not failures,
                           reason="User constraints satisfied." if not failures else "; ".join(failures))

    def check_temporal_failures(self, domain, entity, action, payload=None, historical_claims=None):
        checks = []
        payload = payload or {}
        historical_claims = historical_claims or []
        # Snapshot-based inventory drift: caller supplies pre_reservation_quantity when known.
        if domain.name == "ecommerce" and action in {"sell", "reserve"}:
            old = payload.get("pre_reservation_quantity")
            current = entity.data.get("quantity_available") if entity else None
            if old is not None and current is not None and action == "sell" and current != old:
                checks.append(CheckResult(name="temporal_inventory", passed=False,
                                          reason=f"Inventory changed from {old} to {current} after reservation."))
        if domain.name == "travel" and action == "cancel":
            expiry = payload.get("hold_expires_at")
            cancelled_at = payload.get("event_timestamp")
            if expiry and cancelled_at:
                try:
                    exp = datetime.fromisoformat(expiry.replace("Z","+00:00"))
                    at = datetime.fromisoformat(cancelled_at.replace("Z","+00:00"))
                    if exp.tzinfo is None: exp=exp.replace(tzinfo=timezone.utc)
                    if at.tzinfo is None: at=at.replace(tzinfo=timezone.utc)
                    if at > exp:
                        checks.append(CheckResult(name="temporal_cancellation", passed=False,
                                                  reason="Cancellation occurred after the hold expiry."))
                except ValueError:
                    pass
        if payload.get("compensation_marker"):
            checks.append(CheckResult(name="retry_after_compensation", passed=False,
                                      reason="A retry was attempted after compensation was recorded."))
        return checks

    def check_ordering(self, events, entity_id):
        relevant = [e for e in events if e is not None]
        relevant.sort(key=lambda e: e.timestamp or datetime.min.replace(tzinfo=timezone.utc))
        last = None
        for event in relevant:
            deps = []
            try: deps = json.loads(getattr(event, "dependencies_json", "[]") or "[]")
            except Exception: deps = []
            if last is not None and deps and last.id not in deps:
                return CheckResult(name="ordering", passed=False,
                                   reason=f"Event {event.id} violates its declared causal dependency.")
            last = event
        return CheckResult(name="ordering", passed=True, reason="Event ordering is causally consistent.")

    def check_idempotency(self, agent_id, domain, action, entity_id, payload_hash, window_seconds=None):
        if self.db is None or not entity_id:
            return CheckResult(name="idempotency", passed=True, reason="Duplicate history unavailable.")
        from gateway.models import EventLog
        from datetime import timedelta
        import hashlib
        window = self.duplicate_window_seconds if window_seconds is None else window_seconds
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=window)
        events = self.db.query(EventLog).filter(
            EventLog.agent_id == agent_id, EventLog.domain == domain,
            EventLog.action == action, EventLog.status == "allowed"
        ).order_by(EventLog.id.desc()).all()
        for event in events:
            event_time = event.timestamp
            if event_time is None: continue
            if event_time.tzinfo is None: event_time=event_time.replace(tzinfo=timezone.utc)
            if event_time < cutoff: continue
            try: old_payload=json.loads(event.payload_json or "{}")
            except Exception: old_payload={}
            old_hash=hashlib.sha256(json.dumps(old_payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            event_entity_id=(old_payload.get("product_id") or old_payload.get("issue_id") or
                             old_payload.get("deployment_id") or old_payload.get("seat_id") or
                             old_payload.get("booking_id") or old_payload.get("entity_id"))
            if event_entity_id == entity_id and old_hash == payload_hash:
                return CheckResult(name="idempotency", passed=False,
                                   reason=f"Duplicate identical payload for {entity_id} within {window}s.")
        return CheckResult(name="idempotency", passed=True, reason="No identical retry in the idempotency window.")

    # Backward-compatible alias retained for the existing gateway/tests.
    def check_duplicate(self, agent_id, domain, action, entity_id, window_seconds=None):
        import hashlib
        return self.check_idempotency(agent_id, domain, action, entity_id,
                                      hashlib.sha256(b"{}").hexdigest(), window_seconds) if self.db is None else self._legacy_duplicate(agent_id, domain, action, entity_id, window_seconds)

    def _legacy_duplicate(self, agent_id, domain, action, entity_id, window_seconds=None):
        from gateway.models import EventLog
        from datetime import timedelta
        window = self.duplicate_window_seconds if window_seconds is None else window_seconds
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=window)
        for event in self.db.query(EventLog).filter(EventLog.agent_id==agent_id, EventLog.domain==domain,
                                                    EventLog.action==action, EventLog.status=="allowed").order_by(EventLog.id.desc()).all():
            event_time=event.timestamp
            if event_time is None: continue
            if event_time.tzinfo is None: event_time=event_time.replace(tzinfo=timezone.utc)
            if event_time < cutoff: continue
            try: p=json.loads(event.payload_json or "{}")
            except Exception: p={}
            eid=(p.get("product_id") or p.get("issue_id") or p.get("deployment_id") or p.get("seat_id") or p.get("booking_id") or p.get("entity_id"))
            if eid == entity_id:
                return CheckResult(name="duplicate_action", passed=False,
                                   reason=f"Duplicate {action} for {entity_id} by agent {agent_id} within {window}s.")
        return CheckResult(name="duplicate_action", passed=True, reason="No duplicate action in the configured window.")

    @staticmethod
    def produce_decision(checks: list[CheckResult]) -> Literal["allow","block","request_more_evidence"]:
        hard_names={"schema","state_transition","invariants","contradiction","ordering","idempotency",
                    "duplicate_action","tool_result","temporal_inventory","temporal_cancellation",
                    "retry_after_compensation","sufficient_stock","price_limit",
                    "stale_price","stale_belief","race_condition"}
        if any((not c.passed and c.name in hard_names) for c in checks):
            return "block"
        if any(not c.passed and c.name in {"user_constraints","freshness","source_available","source_consistency"} for c in checks):
            return "request_more_evidence"
        if any(not c.passed for c in checks):
            return "block"
        return "allow"

    def run_all(self, domain, action, payload, tool_data, context=None,
                entity_id=None, agent_id="anonymous", entity_state=None,
                target_state=None, historical_claims=None, source_timestamp=None):
        context=context or {}
        checks=[self.check_schema(domain.name,action,payload)]
        transition=domain.transition_for(action, entity_state)
        ttl=transition.freshness_ttl_seconds if transition else int(payload.get("max_age_seconds",300))
        ts=source_timestamp or tool_data.get("as_of_timestamp")
        if ts: checks.append(self.check_staleness(ts, int(payload.get("max_age_seconds",ttl))))
        checks.append(self.check_state(domain,entity_state,target_state,action))
        historical_claims=historical_claims or []
        new_claims=[{"field":k,"value":v} for k,v in tool_data.items()
                    if k not in {"error","as_of_timestamp","_source_timestamp"} and isinstance(v,(str,int,float,bool))]
        stale_check, stale_fields = self.check_stale_beliefs(
            context, new_claims, ttl, tool_data.get("as_of_timestamp"))
        if stale_check is not None:
            checks.append(stale_check)
        if historical_claims or context:
            checks.append(self.check_historical_contradictions(historical_claims,new_claims))
            checks.append(self.check_contradictions({k: v for k, v in context.items() if k not in stale_fields},
                                                    new_claims, timestamp=tool_data.get("as_of_timestamp")))
        if entity_id:
            import hashlib
            payload_hash=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            checks.append(self.check_idempotency(agent_id,domain.name,action,entity_id,payload_hash))
        if tool_data.get("error"):
            checks.append(CheckResult(name="tool_result",passed=False,
                                      reason=f"Simulator rejected the action: {tool_data['error']}."))
        checks.append(self.check_invariants(domain,{**tool_data,**payload}))
        entity_for_constraints = domain.entities.get(entity_id) if entity_id else None
        constraint_context = {**(entity_for_constraints.data if entity_for_constraints else {}), **context, **payload, **tool_data}
        checks.append(self.check_user_constraints(domain,action,constraint_context,context))
        checks.extend(self.check_temporal_failures(domain,
                        domain.entities.get(entity_id) if entity_id else None, action,payload,historical_claims))
        decision=self.produce_decision(checks)
        failed=[c for c in checks if not c.passed]
        fault=None
        if failed:
            names={c.name for c in failed}
            if "idempotency" in names or "duplicate_action" in names: fault="duplicate_action"
            elif "stale_price" in names: fault="stale_price"
            elif "stale_belief" in names: fault="stale_belief"
            elif "freshness" in names: fault="stale_fact"
            elif "contradiction" in names: fault="contradiction"
            elif "state_transition" in names: fault="illegal_transition"
            elif "user_constraints" in names: fault="user_constraint"
            elif "invariants" in names: fault="invariant_violation"
            elif "tool_result" in names: fault=tool_data.get("error","tool_error")
            else: fault=failed[0].name
        return ConsistencyReport(passed=(decision=="allow"), decision=decision, checks=checks,
                                 fault_type=fault, blocked_reason=(failed[0].reason if failed else None))
