"""Room claims must serialize actual concurrent requests, including overlapping nights."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import threading

from database import SessionLocal
from gateway.beds24 import Beds24Handler
from gateway.models import RoomClaim
from tests.test_beds24 import beds,db,stay,run  # noqa: F401


def test_seven_plus_seven_is_blocked_with_ten_rooms(beds,db):
    a=run(beds,db,payload=stay(quantity=7),session='A')
    b=run(beds,db,payload=stay(quantity=7),session='B')
    assert a['decision']=='allow'
    assert a['result']['pending_claim']['quantity']==7
    assert b['decision']=='block' and b['agent_feedback']['problem']=='race_condition'
    assert b['result']['race_info']['remaining_after_other_claims']==3
    assert '7 pending' in b['reason']
    assert db.query(RoomClaim).count()==1
    assert not any(r.method=='POST' for r in beds['calls'])


def test_simultaneous_sessions_cannot_both_pass(beds):
    start=threading.Barrier(2)
    def task(session):
        with SessionLocal() as db:
            start.wait(timeout=5)
            return Beds24Handler(db,beds['client']).call('check_booking',stay(quantity=7),session_id=session)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(task,'concurrent-A');b=pool.submit(task,'concurrent-B')
        results=[a.result(timeout=10),b.result(timeout=10)]
    assert sorted(r['decision'] for r in results)==['allow','block']
    blocked=next(r for r in results if r['decision']=='block')
    assert blocked['agent_feedback']['problem']=='race_condition'
    with SessionLocal() as db:assert sum(c.quantity for c in db.query(RoomClaim).all())==7


def test_same_agent_recheck_replaces_its_claim(beds,db):
    assert run(beds,db,payload=stay(quantity=7),session='A')['allowed']
    assert run(beds,db,payload=stay(quantity=8),session='A')['allowed']
    assert db.query(RoomClaim).one().quantity==8


def test_request_that_fits_remaining_rooms_passes(beds,db):
    run(beds,db,payload=stay(quantity=7),session='A')
    assert run(beds,db,payload=stay(quantity=3),session='B')['allowed']


def test_expired_claims_do_not_block(beds,db):
    run(beds,db,payload=stay(quantity=7),session='A')
    claim=db.query(RoomClaim).one()
    claim.expires_at=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(seconds=1)
    db.commit()
    assert run(beds,db,payload=stay(quantity=7),session='B')['allowed']


def test_release_only_removes_own_session_claim(beds,db):
    run(beds,db,payload=stay(quantity=6),session='A')
    run(beds,db,payload=stay(quantity=4),session='B')
    result=run(beds,db,action='release_claim',payload={'room_id':762761},session='A')
    assert result['allowed']
    assert db.query(RoomClaim).one().session_id=='B'
    assert run(beds,db,payload=stay(quantity=6),session='C')['allowed']


def test_unfunded_or_stale_checks_do_not_claim_rooms(beds,db):
    assert run(beds,db,payload=stay(quantity=7,budget_limit='1',currency='INR'),session='A')['decision']=='request_more_evidence'
    assert db.query(RoomClaim).count()==0
    run(beds,db,action='get_inventory',session='B')
    beds['price']=6000
    assert run(beds,db,payload=stay(quantity=7),session='B')['decision']=='request_more_evidence'
    assert db.query(RoomClaim).count()==0


def test_pending_claims_share_room_pool_across_occupancy(beds,db):
    run(beds,db,payload=stay(quantity=7,adults=1),session='A')
    assert run(beds,db,payload=stay(quantity=7,adults=2),session='B')['decision']=='block'


def test_overlapping_nights_are_counted_individually(beds,db):
    base=stay();day=datetime.fromisoformat(base['arrival']).date()
    a=stay(arrival=day.isoformat(),departure=(day+timedelta(days=1)).isoformat(),quantity=7)
    b=stay(arrival=(day+timedelta(days=1)).isoformat(),departure=(day+timedelta(days=2)).isoformat(),quantity=7)
    assert run(beds,db,payload=a,session='A')['allowed']
    assert run(beds,db,payload=b,session='B')['allowed']
    # Each night has seven pending, not fourteen: three rooms still fit.
    assert run(beds,db,payload=stay(quantity=3),session='C')['allowed']
    assert run(beds,db,payload=stay(quantity=1),session='D')['decision']=='block'


def test_missing_session_cannot_receive_untracked_clearance(beds,db):
    result=run(beds,db,payload=stay(quantity=1),session=None)
    assert result['decision']=='request_more_evidence'
    assert db.query(RoomClaim).count()==0
