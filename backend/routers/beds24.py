"""Beds24 configuration and explicit, authenticated calendar edits."""
import json
from datetime import timedelta
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from auth import current_admin
from database import get_db
from gateway.models import EventLog
from sqlalchemy.orm import Session
from integrations.beds24 import get_client, Beds24Error
from gateway.beds24 import Stay, configured_ids, snapshot

router=APIRouter(prefix='/beds24',tags=['beds24'],dependencies=[Depends(current_admin)])


@router.get('/status')
def status():
    client=get_client()
    try:property_id,room_id=configured_ids()
    except Beds24Error:property_id=room_id=None
    return {'configured':client.configured and property_id is not None,'property_id':property_id,'room_id':room_id,
        'live_api':True,'booking_writes_enabled':True,'inventory_edits_enabled':True,
        'required_booking_write_scopes':['write:bookings','write:bookings-personal','write:bookings-financial'],
        'note':'Configuration status only; read room inventory to verify the connection.'}


class CalendarEdit(Stay):
    nightly_price: Decimal = Field(ge=0,le=1000000000,max_digits=12,decimal_places=2,allow_inf_nan=False)
    available_rooms: int = Field(strict=True,ge=0,le=100000)
    expected_version: str = Field(pattern=r'^[a-f0-9]{64}$')
    confirm_update: bool = Field(strict=True)


@router.put('/calendar')
def edit_calendar(body:CalendarEdit, db:Session=Depends(get_db), admin=Depends(current_admin)):
    if body.confirm_update is not True:raise HTTPException(400,'Confirm the live Beds24 inventory update.')
    client=get_client()
    try:
        current=snapshot(client,body)
        if current['version']!=body.expected_version:raise HTTPException(409,'Beds24 inventory changed. Read it again before saving.')
        if body.available_rooms>current['room_capacity']:raise HTTPException(400,'Availability cannot exceed the configured number of room units.')
        client.update_calendar(body.room_id,body.arrival,body.departure-timedelta(days=1),body.nightly_price,body.available_rooms)
        refreshed=snapshot(client,body)
        if any(Decimal(day['nightly_price'])!=body.nightly_price or day['available_rooms']!=body.available_rooms for day in refreshed['calendar'] if day['nightly_price'] is not None) or any(day['nightly_price'] is None for day in refreshed['calendar']):
            raise Beds24Error('Update could not be confirmed by read-back. Reload Beds24 before retrying.')
        db.add(EventLog(domain='travel',action='inventory_update',agent_id=admin.username,
            payload_json=json.dumps({'provider':'beds24',**body.model_dump(mode='json')}),
            result_json=json.dumps({'before_version':current['version'],'after':refreshed}),
            status='allowed',reason='Confirmed admin calendar edit, verified by read-back.'))
        db.commit()
        return {'updated':True,'inventory':refreshed,'note':'Daily Price 1 and room availability updated in Beds24. Existing bookings were not changed.'}
    except Beds24Error as exc:raise HTTPException(502,str(exc)) from None
