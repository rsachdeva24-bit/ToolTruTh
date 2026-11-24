"""Editable demo inventory, optimistic edits and agent observation regressions."""
from datetime import datetime, timedelta, timezone
import pytest
from tests.test_api import client, admin_token, auth_headers  # noqa: F401


def flight(**patch):
    return {"flight_number":"TT-101","origin":"DEL","destination":"BOM",
        "departure_at":(datetime.now(timezone.utc)+timedelta(days=30)).isoformat(),
        "ticket_price":"5000.00","currency":"INR","available_seats":10,**patch}


def create(client, headers):
    response=client.post('/travel-inventory',json=flight(),headers=headers)
    assert response.status_code==201,response.text
    return response.json()


def check(client,headers,id,action='check_booking',quantity=3,budget='20000',session='agent-1'):
    payload={'flight_id':id}
    if action=='check_booking':payload.update(quantity=quantity,budget_limit=budget,currency='INR')
    return client.post('/gateway/call',headers=headers,json={'domain':'travel','provider':'own_travel',
        'action':action,'payload':payload,'session_id':session}).json()


def test_all_inventory_endpoints_require_login(client):
    assert client.get('/travel-inventory').status_code in (401,403)
    assert client.post('/travel-inventory',json=flight()).status_code in (401,403)
    assert client.put('/travel-inventory/1',json={**flight(),'version':1}).status_code in (401,403)
    assert client.post('/gateway/call',json={'domain':'travel','provider':'own_travel','action':'get_inventory','payload':{'flight_id':1}}).status_code==401


def test_persistent_edit_detects_stale_agent_view(client,auth_headers):
    f=create(client,auth_headers)
    read=check(client,auth_headers,f['id'],'get_inventory')
    assert read['result']['flight']['available_seats']==10
    edited=client.put(f"/travel-inventory/{f['id']}",headers=auth_headers,json={**flight(ticket_price='6000.00',available_seats=5),'version':1})
    assert edited.status_code==200
    assert edited.json()['version']==2
    assert client.get('/travel-inventory',headers=auth_headers).json()[0]['ticket_price']=='6000.00'
    result=check(client,auth_headers,f['id'])
    assert result['decision']=='request_more_evidence'
    assert result['result']['you_saw']['ticket_price']=='5000.00'
    assert result['result']['flight']['available_seats']==5
    assert check(client,auth_headers,f['id'])['decision']=='allow'
    assert client.get('/travel-inventory',headers=auth_headers).json()[0]['available_seats']==5
    assert client.get('/gateway/evidence/'+result['entity_id']).status_code==401


def test_insufficient_seats_blocks_even_with_stale_view(client,auth_headers):
    f=create(client,auth_headers)
    check(client,auth_headers,f['id'],'get_inventory')
    client.put(f"/travel-inventory/{f['id']}",headers=auth_headers,json={**flight(available_seats=2),'version':1})
    assert check(client,auth_headers,f['id'])['decision']=='block'


def test_conflicting_edit_is_rejected(client,auth_headers):
    f=create(client,auth_headers)
    body={**flight(available_seats=2),'version':1}
    assert client.put(f"/travel-inventory/{f['id']}",headers=auth_headers,json=body).status_code==200
    assert client.put(f"/travel-inventory/{f['id']}",headers=auth_headers,json=body).status_code==409
    assert client.post('/travel-inventory',headers=auth_headers,json=flight()).status_code==409


@pytest.mark.parametrize('patch',[{'ticket_price':'NaN'},{'ticket_price':'-1'},{'ticket_price':'0.001'},
 {'available_seats':-1},{'available_seats':True},{'available_seats':1.5},{'origin':'BOM'},
 {'departure_at':'2020-01-01T00:00:00Z'},{'departure_at':'2027-01-01T00:00:00'}])
def test_bad_inventory_is_rejected(client,auth_headers,patch):
    assert client.post('/travel-inventory',headers=auth_headers,json=flight(**patch)).status_code==422


def test_budget_and_currency_checks(client,auth_headers):
    f=create(client,auth_headers)
    assert check(client,auth_headers,f['id'],budget='14999.99')['decision']=='request_more_evidence'
    assert check(client,auth_headers,f['id'],budget='15000')['decision']=='allow'
    result=client.post('/gateway/call',headers=auth_headers,json={'domain':'travel','provider':'own_travel','action':'check_booking',
        'payload':{'flight_id':f['id'],'quantity':1,'budget_limit':'9000','currency':'USD'}}).json()
    assert result['decision']=='request_more_evidence'


def test_bad_plan_never_crashes(client,auth_headers):
    f=create(client,auth_headers)
    assert check(client,auth_headers,f['id'],quantity=True)['decision']=='block'
    assert check(client,auth_headers,999)['decision']=='block'
