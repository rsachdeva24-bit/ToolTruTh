"""Verified room quotes and availability from Beds24. No booking mutations."""
import hashlib
import json
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator, ValidationError
from gateway.models import AgentObservation, EvidenceNode, EventLog
from integrations.beds24 import get_client, Beds24Error
from gateway import room_claims
from sqlalchemy.exc import OperationalError


class Stay(BaseModel):
    room_id: int = Field(strict=True,gt=0)
    arrival: date
    departure: date
    adults: int = Field(default=2,strict=True,ge=1,le=10)
    quantity: int = Field(default=1,strict=True,ge=1,le=100)
    offer_id: int = Field(default=1,strict=True,gt=0)
    budget_limit: Decimal | None = Field(default=None,ge=0,le=100000000000,allow_inf_nan=False)
    currency: str | None = Field(default=None,pattern=r'^[A-Z]{3}$')

    @model_validator(mode='after')
    def dates_and_budget(self):
        if self.arrival < datetime.now(timezone.utc).date() or not 1<=(self.departure-self.arrival).days<=31:
            raise ValueError('Choose a future stay of 1–31 nights.')
        if self.budget_limit is not None and self.currency is None:
            raise ValueError('Budget currency is required.')
        return self


def configured_ids():
    try:
        prop=int(os.getenv('BEDS24_PROPERTY_ID','0'));room=int(os.getenv('BEDS24_ROOM_ID','0'))
        if min(prop,room)<=0:raise ValueError()
        return prop,room
    except ValueError:raise Beds24Error('Set valid BEDS24_PROPERTY_ID and BEDS24_ROOM_ID in backend/.env.') from None


class RoomCapacityExceeded(Beds24Error):
    pass


def snapshot(client,stay):
    prop,room_id=configured_ids()
    if stay.room_id!=room_id:raise Beds24Error('This room is not the configured Beds24 room.')
    room=client.room(prop,room_id)
    maximum = room.get('max_guests')
    if type(maximum) is int and maximum > 0 and stay.adults > maximum:
        raise RoomCapacityExceeded(f"Room capacity exceeded: requested {stay.adults} adults per room; Beds24 permits at most {maximum} guests per room.")
    days=client.calendar(room_id,stay.arrival,stay.departure-timedelta(days=1))
    offers=client.offers(room_id,stay.arrival,stay.departure,stay.adults)
    selected=next((o for o in offers if o['offer_id']==stay.offer_id),None)
    current={**room,'arrival':stay.arrival.isoformat(),'departure':stay.departure.isoformat(),
        'nights':(stay.departure-stay.arrival).days,'adults_per_room':stay.adults,
        'calendar':days,'offer_id':stay.offer_id,'total_per_room':selected['total_per_room'] if selected else None,
        'available_rooms':min([d['available_rooms'] for d in days]+([selected['available_rooms']] if selected else [])),
        'bookable_offer':selected is not None}
    current['version']=hashlib.sha256(json.dumps(current,sort_keys=True).encode()).hexdigest()
    current['fetched_at']=datetime.now(timezone.utc).isoformat()
    return current


class Beds24Handler:
    def __init__(self,db,client=None):self.db=db;self.client=client or get_client()

    def call(self,action,payload,agent_id='website',context_snapshot=None,session_id=None):
        try:
            return self._call(action,payload,agent_id,context_snapshot,session_id)
        except (OperationalError, RuntimeError):
            self.db.rollback()
            return self.finish(action,payload,agent_id,'request_more_evidence',
                'Room claims could not be locked or persisted. Do not proceed; retry the check.',persist=False)

    def _call(self,action,payload,agent_id,context_snapshot,session_id):
        if action=='release_claim':
            try: _, room_id=configured_ids()
            except Beds24Error as exc:return self.finish(action,payload,agent_id,'request_more_evidence',str(exc))
            if type(payload.get('room_id')) is not int or payload['room_id']!=room_id or not session_id:
                return self.finish(action,payload,agent_id,'block','Release requires the configured room and the original session_id.')
            room_claims.lock_room(self.db,room_id)
            count=room_claims.release(self.db,room_id,session_id)
            return self.finish(action,payload,agent_id,'allow',f'Released {count} pending claim(s) for this session.')
        try:
            if action not in ('get_inventory','check_booking'):raise ValueError('Unsupported action.')
            stay=Stay.model_validate(payload)
        except (ValidationError,ValueError):
            return self.finish(action,payload,agent_id,'block','Enter a configured room, valid stay dates, rooms requested and budget currency.')
        if action=='check_booking':
            room_claims.lock_room(self.db,stay.room_id)
        try:current=snapshot(self.client,stay)
        except RoomCapacityExceeded as exc:
            return self.finish(action,payload,agent_id,'block',str(exc),
                entity=f"beds24:{stay.room_id}:{stay.arrival}:{stay.departure}:{stay.adults}:{stay.offer_id}",
                checks=[{'name':'room_capacity','passed':False,'reason':str(exc)}])
        except Beds24Error as exc:return self.finish(action,payload,agent_id,'request_more_evidence',str(exc))
        entity=f"beds24:{current['room_id']}:{stay.arrival}:{stay.departure}:{stay.adults}:{stay.offer_id}"
        previous=None
        if session_id:
            previous=self.db.query(AgentObservation).filter_by(session_id=session_id,entity_id=entity,provider='beds24').order_by(AgentObservation.id.desc()).first()
        seen=json.loads(previous.snapshot_json) if previous else None
        checks=[];total=None;race_info=None;pending_claim=None
        if action=='check_booking':
            checks.extend([
                {'name':'bookable_offer','passed':current['bookable_offer'],'reason':'A current Beds24 quote must be available for these dates and guests.'},
                {'name':'sufficient_rooms','passed':stay.quantity<=current['available_rooms'],'reason':f"Requested {stay.quantity} rooms; {current['available_rooms']} available throughout the stay."}])
            if seen:
                checks.append({'name':'freshness','passed':seen['version']==current['version'],
                    'reason':f"Agent previously saw {seen['total_per_room']} {seen['currency']} per room/stay and {seen['available_rooms']} rooms; now {current['total_per_room']} {current['currency']} and {current['available_rooms']} rooms. Review changes before proceeding."})
            if current['total_per_room'] is not None:
                total=Decimal(current['total_per_room'])*stay.quantity
                if stay.budget_limit is not None:
                    checks.append({'name':'budget','passed':stay.currency==current['currency'] and total<=stay.budget_limit,
                        'reason':f"Total {total} {current['currency']} for {stay.quantity} room(s); budget {stay.budget_limit} {stay.currency}."})
            if not session_id:
                checks.append({'name':'session','passed':False,'reason':'Provide session_id so competing room requests can be checked and tracked.'})
            else:
                race_check,race_info=room_claims.check_claims(self.db,stay,current,session_id)
                checks.append(race_check)
        decision='allow'
        if any(not c['passed'] for c in checks):
            decision='block' if any(not c['passed'] and c['name'] in ('bookable_offer','sufficient_rooms','race_condition') for c in checks) else 'request_more_evidence'
        if action=='check_booking' and decision=='allow':
            pending_claim=room_claims.claim(self.db,stay,agent_id,session_id)
        now=datetime.now(timezone.utc).replace(tzinfo=None)
        for field,value in [('quantity_available',current['available_rooms']),('price',current['total_per_room']),('currency',current['currency']),('version',current['version'])]:
            self.db.add(EvidenceNode(node_type='claim',entity_id=entity,claim=f'{field}={value}',source='beds24',provider='beds24',
                confidence='1.0',schema_version='1.0',timestamp=now,fetched_at=now,resource_id=str(stay.room_id)))
        if session_id:self.db.add(AgentObservation(session_id=session_id,agent_id=agent_id,entity_id=entity,provider='beds24',snapshot_json=json.dumps(current),observed_at=now))
        failures=[c for c in checks if not c['passed']]
        primary=next((c for c in failures if c['name'] in ('bookable_offer','sufficient_rooms','race_condition')),failures[0] if failures else None)
        reason=primary['reason'] if primary else 'Inventory read completed. No room-count or budget approval was performed.' if action=='get_inventory' else 'All room booking checks passed; pending ToolTruth claim recorded.'
        return self.finish(action,payload,agent_id,decision,reason,current,seen,entity,checks,total,race_info,pending_claim)

    def finish(self,action,payload,agent_id,decision,reason,current=None,seen=None,entity=None,checks=None,total=None,race_info=None,pending_claim=None,persist=True):
        booking_checked=action=='check_booking' and bool(checks)
        result={'inventory':current,'you_saw':seen,'total_amount':str(total) if total is not None else None,'live_api':True,
            'booking_checked':booking_checked,'race_info':race_info,'pending_claim':pending_claim}
        if persist:
            self.db.add(EventLog(domain='travel',action=action,payload_json=json.dumps({'provider':'beds24',**payload}),result_json=json.dumps(result),agent_id=agent_id,
                status='allowed' if decision=='allow' else 'blocked',reason=reason))
            self.db.commit()
        failed=[c for c in (checks or []) if not c['passed']]
        problem='race_condition' if any(c['name']=='race_condition' for c in failed) else failed[0]['name'] if failed else None
        return {'provider':'beds24','action':action,'decision':decision,'allowed':decision=='allow','reason':reason,'entity_id':entity,'result':result,'checks':checks or [],
            'agent_feedback':{'decision':decision,'problem':problem,'why':reason,'now':current,'you_saw':seen,
                'race_info':race_info,'pending_claim':pending_claim,
                'next_step':('Inventory read only. Run check_booking to verify requested rooms and budget.' if action=='get_inventory'
                    else 'Pending ToolTruth claim released.' if action=='release_claim'
                    else 'Pending claim lasts 120 seconds. No Beds24 rooms are reserved. Recheck before acting, or release the claim if abandoning this plan.') if decision=='allow'
                    else 'Do not book. Review the reason. Wait for competing claims to expire, release your own abandoned claim, or request fewer rooms, then check again.'}}
