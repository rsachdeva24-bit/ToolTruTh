"""Beds24 integration: no real provider writes or network access in tests."""
import asyncio
import copy
import json
from datetime import datetime,timedelta,timezone
import httpx
import pytest

from database import SessionLocal
from gateway.beds24 import Beds24Handler
from gateway.models import AgentObservation
from integrations.beds24 import Beds24Client,Beds24Error
from tests.test_api import client,admin_token,auth_headers  # noqa: F401


def dates():
    arrival=(datetime.now(timezone.utc)+timedelta(days=7)).date()
    return arrival.isoformat(),(arrival+timedelta(days=2)).isoformat()


def stay(**patch):
    start,end=dates()
    return {'room_id':762761,'arrival':start,'departure':end,'adults':2,**patch}


@pytest.fixture
def beds(monkeypatch):
    for key,value in {'BEDS24_REFRESH_TOKEN':'secret-refresh','BEDS24_PROPERTY_ID':'370488','BEDS24_ROOM_ID':'762761'}.items():monkeypatch.setenv(key,value)
    state={'price':5000,'available':10,'calls':[],'tokens':0,'status':200,'no_quote':False,'missing_day':False,'post_ok':True}
    def handler(request):
        state['calls'].append(request)
        if request.url.path.endswith('/authentication/token'):
            state['tokens']+=1
            assert request.headers['refreshToken']=='secret-refresh'
            return httpx.Response(200,json={'token':f'access-{state["tokens"]}','expiresIn':86400})
        assert request.headers['token'].startswith('access-')
        if state['status']!=200:return httpx.Response(state['status'],json={'secret':'secret-refresh'})
        path=request.url.path
        if path.endswith('/properties'):
            data=[{'id':370488,'name':'Demo Hotel','currency':'INR','roomTypes':[{'id':762761,'name':'Standard Room','qty':10,'maxPeople':2}]}]
        elif path.endswith('/inventory/rooms/calendar'):
            if request.method=='POST':
                if not state['post_ok']:return httpx.Response(200,json=[{'success':False,'errors':[{'message':'secret-refresh'}]}])
                update=json.loads(request.content)[0]['calendar'][0]
                state['price']=update['price1'];state['available']=update['numAvail']
                return httpx.Response(200,json=[{'success':True}])
            start=request.url.params['startDate'];end=request.url.params['endDate']
            rows=[] if state['missing_day'] else [{'from':start,'to':end,'price1':state['price'],'numAvail':state['available'],'minStay':1,'maxStay':365}]
            data=[{'roomId':762761,'propertyId':370488,'calendar':rows}]
        elif path.endswith('/inventory/rooms/offers'):
            data=[{'roomId':762761,'propertyId':370488,'offers':[] if state['no_quote'] else [{'offerId':1,'offerName':'Standard','price':state['price']*2,'unitsAvailable':state['available']}]}]
        else:raise AssertionError('Unexpected provider endpoint')
        return httpx.Response(200,json={'success':True,'data':data,'pages':{'nextPageExists':False}})
    api=Beds24Client('secret-refresh',transport=httpx.MockTransport(handler))
    monkeypatch.setattr('gateway.beds24.get_client',lambda:api)
    monkeypatch.setattr('routers.beds24.get_client',lambda:api)
    state['client']=api
    yield state
    api.close()


@pytest.fixture
def db():
    session=SessionLocal();yield session;session.close()


def run(beds,db,action='check_booking',payload=None,session='s1'):
    return Beds24Handler(db,beds['client']).call(action,payload or stay(),session_id=session)


def test_live_reads_and_session_drift(beds,db):
    first=run(beds,db,'get_inventory')
    assert first['allowed'] and first['result']['inventory']['total_per_room']=='10000'
    assert first['result']['inventory']['available_rooms']==10
    beds['price']=6000;beds['available']=5
    result=run(beds,db)
    assert result['decision']=='request_more_evidence'
    assert result['result']['you_saw']['total_per_room']=='10000'
    assert result['result']['inventory']['total_per_room']=='12000'
    assert run(beds,db)['decision']=='allow'
    assert beds['tokens']==1


def test_checkout_excluded_and_compressed_calendar_expands(beds,db):
    result=run(beds,db,'get_inventory')['result']['inventory']
    assert len(result['calendar'])==2
    request=next(r for r in beds['calls'] if r.url.path.endswith('/calendar'))
    assert request.url.params['endDate']==result['calendar'][-1]['date']
    assert request.url.params['endDate']!=stay()['departure']


@pytest.mark.parametrize('budget,currency,expected',[('20000','INR','allow'),('19999.99','INR','request_more_evidence'),('20000','USD','request_more_evidence')])
def test_total_stay_budget_for_multiple_rooms(beds,db,budget,currency,expected):
    result=run(beds,db,payload=stay(quantity=2,budget_limit=budget,currency=currency))
    assert result['decision']==expected
    assert result['result']['total_amount']=='20000'


def test_insufficient_rooms_is_hard_failure(beds,db):
    beds['available']=1
    assert run(beds,db,payload=stay(quantity=2))['decision']=='block'


def test_missing_quote_does_not_allow_booking(beds,db):
    beds['no_quote']=True
    assert run(beds,db)['decision']=='block'
    assert run(beds,db,'get_inventory')['result']['inventory']['bookable_offer'] is False


def test_missing_calendar_is_unverified(beds,db):
    beds['missing_day']=True
    assert run(beds,db)['decision']=='request_more_evidence'


@pytest.mark.parametrize('patch',[{'room_id':True},{'room_id':'762761'},{'departure':'2020-01-01'},{'adults':0},{'quantity':True},{'budget_limit':'NaN','currency':'INR'},{'budget_limit':100}])
def test_bad_requests_do_not_reach_provider(beds,db,patch):
    assert run(beds,db,payload=stay(**patch))['decision']=='block'
    assert not beds['calls']


def test_other_room_not_accessible(beds,db):
    assert run(beds,db,payload=stay(room_id=999))['decision']=='request_more_evidence'
    assert not beds['calls']


@pytest.mark.parametrize('status',[403,429,503])
def test_errors_hide_provider_secrets(beds,db,status):
    beds['status']=status
    result=run(beds,db)
    assert result['decision']=='request_more_evidence'
    assert 'secret-refresh' not in json.dumps(result)


def test_private_gateway_evidence_history(client,auth_headers,beds):
    body={'domain':'travel','provider':'beds24','action':'get_inventory','payload':stay(),'session_id':'browser'}
    assert client.post('/gateway/call',json=body).status_code==401
    response=client.post('/gateway/call',headers=auth_headers,json=body)
    assert response.status_code==200 and response.json()['allowed']
    entity=response.json()['entity_id']
    assert client.get('/gateway/evidence/'+entity).status_code==401
    assert client.get('/gateway/history/'+entity).status_code==401
    assert client.get('/gateway/history/'+entity,headers=auth_headers).json()['readings'][0]['price']=='10000'
    assert client.post('/gateway/call',headers=auth_headers,json={**body,'domain':'ecommerce'}).status_code==400
    assert client.post('/gateway/call',headers=auth_headers,json={**body,'provider':'duffel'}).status_code==400


def test_edit_requires_login_confirmation_and_current_version(client,auth_headers,beds):
    body={'domain':'travel','provider':'beds24','action':'get_inventory','payload':stay()}
    current=client.post('/gateway/call',headers=auth_headers,json=body).json()['result']['inventory']
    edit={**stay(),'expected_version':current['version'],'nightly_price':'6000.00','available_rooms':2,'confirm_update':True}
    assert client.put('/beds24/calendar',json=edit).status_code in (401,403)
    assert client.put('/beds24/calendar',headers=auth_headers,json={**edit,'confirm_update':False}).status_code==400
    assert client.put('/beds24/calendar',headers=auth_headers,json={**edit,'available_rooms':11}).status_code==400
    assert not any(r.method=='POST' for r in beds['calls'])
    response=client.put('/beds24/calendar',headers=auth_headers,json=edit)
    assert response.status_code==200,response.text
    assert response.json()['updated']
    assert beds['price']==6000 and beds['available']==2
    assert client.put('/beds24/calendar',headers=auth_headers,json=edit).status_code==409


def test_failed_provider_write_is_not_reported_as_success(client,auth_headers,beds):
    body={'domain':'travel','provider':'beds24','action':'get_inventory','payload':stay()}
    current=client.post('/gateway/call',headers=auth_headers,json=body).json()['result']['inventory']
    beds['post_ok']=False
    edit={**stay(),'expected_version':current['version'],'nightly_price':'6000','available_rooms':2,'confirm_update':True}
    response=client.put('/beds24/calendar',headers=auth_headers,json=edit)
    assert response.status_code==502 and 'secret-refresh' not in response.text
    assert sum(r.method=='POST' for r in beds['calls'])==1


def test_status_has_no_tokens(client,auth_headers,beds):
    assert client.get('/beds24/status').status_code in (401,403)
    response=client.get('/beds24/status',headers=auth_headers)
    assert response.json()['configured'] and response.json()['room_id']==762761
    assert 'secret-refresh' not in response.text


def test_mcp_tools_route_to_rooms(client,auth_headers,beds):
    from mcp_server import GatewayClient,build_server
    from tests.test_api import ADMIN_USER,ADMIN_PASS
    server=build_server(GatewayClient(http=client,username=ADMIN_USER,password=ADMIN_PASS))
    data=asyncio.run(server.call_tool('get_room_inventory',stay()))
    blocks=data[0] if isinstance(data,tuple) else data
    assert '10000' in blocks[0].text


def test_missing_configuration_never_calls_network(monkeypatch):
    monkeypatch.delenv('BEDS24_REFRESH_TOKEN',raising=False)
    api=Beds24Client(transport=httpx.MockTransport(lambda r:pytest.fail('Network not expected')))
    try:
        with pytest.raises(Beds24Error,match='not configured'):api.room(370488,762761)
    finally:api.close()


def test_eleven_requested_rooms_blocks_with_ten_available(client,auth_headers,beds):
    response=client.post('/gateway/call',headers=auth_headers,json={
        'domain':'travel','provider':'beds24','action':'check_booking','payload':stay(quantity=11)})
    assert response.status_code==200
    data=response.json()
    assert data['decision']=='block' and data['allowed'] is False
    assert data['result']['booking_checked'] is True
    rule=next(c for c in data['checks'] if c['name']=='sufficient_rooms')
    assert rule['passed'] is False and 'Requested 11 rooms; 10 available' in rule['reason']


def test_inventory_read_is_explicitly_not_booking_approval(beds,db):
    data=run(beds,db,'get_inventory',payload=stay(quantity=11))
    assert data['action']=='get_inventory'
    assert data['result']['booking_checked'] is False
    assert 'No room-count or budget approval' in data['reason']
    assert 'Run check_booking' in data['agent_feedback']['next_step']


def test_ten_requested_rooms_can_pass_with_ten_available(beds,db):
    data=run(beds,db,payload=stay(quantity=10))
    assert data['decision']=='allow' and data['result']['booking_checked'] is True


def test_guest_capacity_blocks_before_calendar_or_offer_lookup(beds, db):
    beds['no_quote'] = True
    out = run(beds, db, payload=stay(adults=4))
    assert out['decision'] == 'block'
    assert out['agent_feedback']['problem'] == 'room_capacity'
    assert 'at most 2' in out['reason']
    assert not any('/inventory/rooms/' in str(req.url) for req in beds['calls'])
    assert out['result']['pending_claim'] is None
