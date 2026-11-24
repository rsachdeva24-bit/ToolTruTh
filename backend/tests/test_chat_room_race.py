"""Chat race tool exercises authenticated HTTP, independent sessions and real DB locks."""
import asyncio
import json
import threading

import pytest
from database import SessionLocal
from gateway.models import RoomClaim
from mcp_server import GatewayClient, build_server, run_room_race_demo
from tests.test_beds24 import beds, client, admin_token, auth_headers, stay  # noqa: F401


def gateway(client, auth_headers):
    gw = GatewayClient(http=client, session_id='normal-chat-session')
    gw._token = auth_headers['Authorization'].split(' ', 1)[1]
    return gw


def test_chat_tool_runs_concurrent_sessions_and_releases(beds, client, auth_headers, monkeypatch):
    start = threading.Barrier(2)
    original = GatewayClient.call
    def call(self, action, *args, **kwargs):
        if action == 'check_booking':
            start.wait(timeout=5)  # fails if the implementation runs the two checks sequentially
        return original(self, action, *args, **kwargs)
    monkeypatch.setattr(GatewayClient, 'call', call)
    server = build_server(gateway(client, auth_headers))
    res = asyncio.run(server.call_tool('demo_room_race', stay()))
    blocks = res[0] if isinstance(res, tuple) else res
    result = json.loads(blocks[0].text)
    assert result['race_detected'] and result['status'] == 'race_detected'
    agents = result['agents']
    assert len({a['session_id'] for a in agents}) == 2
    assert all(a['inventory_read']['now']['available_rooms'] == 10 for a in agents)
    assert sorted(a['booking_check']['decision'] for a in agents) == ['allow', 'block']
    assert result['cleanup']['released']
    with SessionLocal() as db:
        assert db.query(RoomClaim).count() == 0
    assert not any(r.method == 'POST' for r in beds['calls'])


def test_demo_that_fits_does_not_invent_a_race(beds, client, auth_headers):
    result = run_room_race_demo(gateway(client, auth_headers), **stay(), quantity_a=3, quantity_b=3)
    assert not result['race_detected'] and result['status'] == 'no_race_demonstrated'
    assert all(a['booking_check']['decision'] == 'allow' for a in result['agents'])
    assert result['cleanup']['released']


def test_failed_reads_do_not_start_checks(beds, client, auth_headers):
    beds['status'] = 503
    result = run_room_race_demo(gateway(client, auth_headers), **stay())
    assert result['status'] == 'unverified' and not result['race_detected']
    assert all('booking_check' not in a for a in result['agents'])
    assert result['cleanup']['released']


def test_partial_exception_still_releases_both_sessions(beds, client, auth_headers, monkeypatch):
    original = GatewayClient.call
    def call(self, action, *args, **kwargs):
        if action == 'check_booking' and self.agent_id.endswith('B'):
            raise RuntimeError('interrupted')
        return original(self, action, *args, **kwargs)
    monkeypatch.setattr(GatewayClient, 'call', call)
    result = run_room_race_demo(gateway(client, auth_headers), **stay())
    assert result['status'] == 'unverified' and result['cleanup']['released']
    with SessionLocal() as db:
        assert db.query(RoomClaim).count() == 0


@pytest.mark.parametrize('qty', [0, -1, 101, True])
def test_bad_quantities_do_not_reach_provider(beds, client, auth_headers, qty):
    result = run_room_race_demo(gateway(client, auth_headers), **stay(), quantity_a=qty)
    assert result['status'] == 'invalid_request' and not beds['calls']


def test_cleanup_preserves_the_normal_chat_claim(beds, client, auth_headers):
    gw = gateway(client, auth_headers)
    assert gw.call('check_booking', {**stay(), 'quantity': 1}, domain='travel', provider='beds24')['decision'] == 'allow'
    result = run_room_race_demo(gw, **stay(), quantity_a=3, quantity_b=3)
    assert result['cleanup']['released']
    with SessionLocal() as db:
        remaining = db.query(RoomClaim).all()
        assert len(remaining) == 1 and remaining[0].session_id == 'normal-chat-session'


def test_cleanup_failure_is_reported(beds, client, auth_headers, monkeypatch):
    original = GatewayClient.call
    def call(self, action, *args, **kwargs):
        if action == 'release_claim':
            return {'decision': 'request_more_evidence', 'why': 'Unavailable'}
        return original(self, action, *args, **kwargs)
    monkeypatch.setattr(GatewayClient, 'call', call)
    result = run_room_race_demo(gateway(client, auth_headers), **stay())
    assert not result['cleanup']['released']
    assert '120 seconds' in result['cleanup']['note']
