"""Verify plans against user-managed demo flights without reserving seats."""
import json
from datetime import datetime, timezone
from decimal import Decimal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from gateway.models import AgentObservation, EvidenceNode, EventLog
from models import TravelFlight
from routers.travel_inventory import output


class ReadRequest(BaseModel):
    flight_id: int = Field(strict=True, ge=1)


class CheckRequest(ReadRequest):
    quantity: int = Field(strict=True, ge=1, le=100000)
    budget_limit: Decimal | None = Field(default=None, ge=0, le=100000000000000, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


def call(db: Session, action, payload, agent_id="website", session_id=None):
    if action not in {"get_inventory", "check_booking"}:
        return finish(db, action, payload, agent_id, "block", "Unsupported own-inventory action.")
    try:
        body = (ReadRequest if action == "get_inventory" else CheckRequest).model_validate(payload)
        if action == "check_booking" and body.budget_limit is not None and not body.currency:
            raise ValueError("Currency is required with a budget.")
    except (ValidationError, ValueError):
        return finish(db, action, payload, agent_id, "block", "Enter a valid flight, whole-number seats requested, and budget with currency.")
    row = db.get(TravelFlight, body.flight_id)
    if row is None:
        return finish(db, action, payload, agent_id, "block", "Flight not found.")
    now = output(row)
    entity = f"own-travel:{row.id}"
    previous = None
    if session_id:
        previous = db.query(AgentObservation).filter_by(session_id=session_id, entity_id=entity,
            provider="own_travel").order_by(AgentObservation.id.desc()).first()
    seen = json.loads(previous.snapshot_json) if previous else None
    checks = []
    total = None
    if action == "check_booking":
        total = Decimal(row.price_minor) * body.quantity / 100
        checks.append({"name":"departure", "passed":row.departure_at > datetime.now(timezone.utc).replace(tzinfo=None),
                       "reason":"Departure must be in the future."})
        checks.append({"name":"sufficient_seats", "passed":body.quantity <= row.available_seats,
                       "reason":f"Requested {body.quantity} seats; {row.available_seats} available."})
        if seen:
            checks.append({"name":"freshness", "passed":seen["version"] == now["version"],
                "reason":f"Agent saw version {seen['version']}: {seen['ticket_price']} {seen['currency']}, {seen['available_seats']} seats. Current version {now['version']}: {now['ticket_price']} {now['currency']}, {now['available_seats']} seats."})
        if body.budget_limit is not None:
            checks.append({"name":"budget", "passed":body.currency == row.currency and total <= body.budget_limit,
                "reason":f"Total {total:.2f} {row.currency}; user budget {body.budget_limit} {body.currency}. Currencies must match."})
    decision = "allow"
    if any(not c['passed'] for c in checks):
        decision = "block" if any(not c['passed'] and c['name'] in {'departure','sufficient_seats'} for c in checks) else "request_more_evidence"
    stamp = datetime.now(timezone.utc).replace(tzinfo=None)
    for field in ("ticket_price", "currency", "available_seats", "version"):
        db.add(EvidenceNode(node_type="claim", entity_id=entity, claim=f"{field}={now[field]}", source="own_travel",
            provider="own_travel", confidence="1.0", schema_version="1.0", timestamp=stamp,
            fetched_at=stamp, source_updated_at=row.updated_at))
    if session_id:
        db.add(AgentObservation(session_id=session_id, agent_id=agent_id, entity_id=entity, provider="own_travel",
                               snapshot_json=json.dumps(now), observed_at=stamp))
    reason = next((c['reason'] for c in checks if not c['passed']), "Checks passed against your own demo inventory.")
    return finish(db, action, payload, agent_id, decision, reason, now, seen, entity, checks, total)


def finish(db, action, payload, agent_id, decision, reason, now=None, seen=None, entity=None, checks=None, total=None):
    result = {"flight":now, "you_saw":seen, "total_amount":f"{total:.2f}" if total is not None else None,
              "demo_inventory":True}
    db.add(EventLog(domain="travel",action=action,payload_json=json.dumps({"provider":"own_travel",**payload}),
        result_json=json.dumps(result),agent_id=agent_id,status="allowed" if decision=='allow' else "blocked",reason=reason))
    db.commit()
    return {"provider":"own_travel", "decision":decision,"allowed":decision=='allow',"reason":reason,
        "result":result,"entity_id":entity,"checks":checks or [],
        "agent_feedback":{"decision":decision,"why":reason,"now":now,"you_saw":seen,
            "next_step":"Demo check only; seats are not reserved." if decision=='allow' else "Do not proceed. Review the updated inventory and check again."}}
