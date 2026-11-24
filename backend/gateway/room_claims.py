"""Database-serialized pending approvals across workers and overlapping room nights."""
import hashlib
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from gateway.models import RoomClaim

CLAIM_TTL_SECONDS = 120


def lock_room(db, room_id):
    dialect = db.get_bind().dialect.name
    if dialect == 'sqlite':
        # Acquired before any claim reads; held through evidence, intent and event commit.
        db.execute(text('BEGIN IMMEDIATE'))
    elif dialect == 'postgresql':
        # Transaction-scoped per-room lock also coordinates independent API workers.
        key = int.from_bytes(hashlib.sha256(f'beds24:room:{room_id}'.encode()).digest()[:8], 'big', signed=True)
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': key})
    else:
        raise RuntimeError('Room-claim locking is not supported by this database.')


def check_claims(db, stay, current, session_id):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.query(RoomClaim).filter(RoomClaim.room_id == stay.room_id, RoomClaim.expires_at <= now).delete(synchronize_session=False)
    others = db.query(RoomClaim).filter(
        RoomClaim.room_id == stay.room_id, RoomClaim.session_id != session_id,
        RoomClaim.expires_at > now, RoomClaim.arrival < stay.departure,
        RoomClaim.departure > stay.arrival).all()
    nights = []
    for night in current['calendar']:
        day = date.fromisoformat(night['date'])
        pending = sum(row.quantity for row in others if row.arrival <= day < row.departure)
        capacity = max(0, min(night['available_rooms'], current['available_rooms']))
        nights.append({'date': day.isoformat(), 'live_available': capacity,
                       'pending_for_other_agents': pending, 'remaining_after_claims': max(0, capacity-pending)})
    remaining = min(n['remaining_after_claims'] for n in nights)
    limiting = next(n for n in nights if n['remaining_after_claims'] == remaining)
    passed = stay.quantity <= remaining
    reason = (f"Requested {stay.quantity} rooms; {remaining} remain after other pending ToolTruth claims."
              if passed else
              f"Race condition on {limiting['date']}: {limiting['live_available']} rooms live, "
              f"{limiting['pending_for_other_agents']} pending for other agents; only {remaining} remain, "
              f"so another {stay.quantity} would exceed availability.")
    return {'name': 'race_condition', 'passed': passed, 'reason': reason,
            'evidence': [{'claim': f"available={n['live_available']}; pending={n['pending_for_other_agents']}; remaining={n['remaining_after_claims']}",
                          'source': 'Beds24 + ToolTruth pending claims', 'date': n['date']} for n in nights]}, {
                'remaining_after_other_claims': remaining, 'nights': nights,
                'competing_claims': [{'quantity': r.quantity, 'arrival': r.arrival.isoformat(),
                    'departure': r.departure.isoformat(), 'expires_at': r.expires_at.isoformat()+'Z'} for r in others]}


def claim(db, stay, agent_id, session_id):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # A session revises its one plan for this room; previous approvals are replaced.
    db.query(RoomClaim).filter_by(room_id=stay.room_id, session_id=session_id).delete(synchronize_session=False)
    expiry = now + timedelta(seconds=CLAIM_TTL_SECONDS)
    db.add(RoomClaim(room_id=stay.room_id, session_id=session_id, agent_id=agent_id,
        arrival=stay.arrival, departure=stay.departure, quantity=stay.quantity,
        created_at=now, expires_at=expiry))
    return {'quantity': stay.quantity, 'expires_at': expiry.isoformat()+'Z',
            'ttl_seconds': CLAIM_TTL_SECONDS, 'scope': 'ToolTruth only; no Beds24 reservation'}


def release(db, room_id, session_id):
    return db.query(RoomClaim).filter_by(room_id=room_id, session_id=session_id).delete(synchronize_session=False)
