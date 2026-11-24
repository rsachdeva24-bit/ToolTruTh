"""Fixed-origin Beds24 V2 client with cached access tokens and safe errors."""
import os
import threading
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import httpx


class Beds24Error(Exception):
    pass


def money(value):
    if isinstance(value, bool) or not isinstance(value,(str,int,float,Decimal)):
        raise ValueError('Invalid amount.')
    try:
        result=Decimal(str(value))
    except InvalidOperation:
        raise ValueError('Invalid amount.') from None
    if not result.is_finite() or result<0:
        raise ValueError('Amount must be finite and nonnegative.')
    return result


class Beds24Client:
    def __init__(self, refresh_token=None, transport=None, clock=time.monotonic):
        self._refresh=refresh_token if refresh_token is not None else os.getenv('BEDS24_REFRESH_TOKEN','')
        self._http=httpx.Client(base_url='https://beds24.com/api/v2',transport=transport,timeout=25,follow_redirects=False)
        self._token=None;self._expires=0;self._clock=clock;self._lock=threading.Lock()

    @property
    def configured(self): return bool(self._refresh)

    def close(self): self._http.close()

    def _access_token(self, force=False):
        with self._lock:
            if not self.configured: raise Beds24Error('Beds24 is not configured. Set BEDS24_REFRESH_TOKEN in backend/.env.')
            if not force and self._token and self._clock()<self._expires:return self._token
            try:
                r=self._http.get('/authentication/token',headers={'refreshToken':self._refresh})
                body=r.json()
                if r.status_code!=200 or not isinstance(body,dict) or not isinstance(body.get('token'),str) or not body['token']:
                    raise Beds24Error('Beds24 authentication failed. Check the refresh token and API permissions.')
                expiry=float(body.get('expiresIn',0))
                if not 0<expiry<=604800: raise Beds24Error('Beds24 returned an invalid token expiry.')
                self._token=body['token'];self._expires=self._clock()+max(0,expiry-60)
                return self._token
            except (httpx.HTTPError,ValueError,TypeError):
                raise Beds24Error('Beds24 authentication is unavailable. No action was verified.') from None

    def request(self,method,path,**kwargs):
        for attempt in range(2):
            token=self._access_token(force=attempt==1)
            try:r=self._http.request(method,path,headers={'token':token,'accept':'application/json'},**kwargs)
            except httpx.HTTPError:raise Beds24Error('Cannot reach Beds24. Try again later.') from None
            if r.status_code==401 and method=='GET' and attempt==0:continue
            if r.status_code in (401,403):raise Beds24Error('Beds24 refused access. Check token scopes and property access.')
            if not 200<=r.status_code<300:raise Beds24Error(f'Beds24 returned HTTP {r.status_code}; verification is unavailable.')
            try:body=r.json()
            except ValueError:raise Beds24Error('Beds24 returned invalid JSON.') from None
            if method=='POST':
                if not isinstance(body,list) or not body or any(not isinstance(item,dict) or item.get('success') is not True or item.get('errors') for item in body):
                    raise Beds24Error('Beds24 did not confirm the update. Reload the calendar before trying again.')
                return body
            if not isinstance(body,dict) or body.get('success') is not True or not isinstance(body.get('data'),list):
                raise Beds24Error('Beds24 returned an unsuccessful or incomplete response.')
            if isinstance(body.get('pages'),dict) and body['pages'].get('nextPageExists'):
                raise Beds24Error('Beds24 returned incomplete paginated results; narrow the requested room/date range.')
            return body['data']
        raise Beds24Error('Beds24 authentication failed.')

    def room(self,property_id,room_id):
        data=self.request('GET','/properties',params={'id':property_id,'includeAllRooms':'true'})
        props=[p for p in data if isinstance(p,dict) and p.get('id')==property_id]
        if len(props)!=1:raise Beds24Error('The configured property is not accessible.')
        prop=props[0]
        rooms=[r for r in prop.get('roomTypes',[]) if isinstance(r,dict) and r.get('id')==room_id]
        if len(rooms)!=1:raise Beds24Error('The requested room does not belong to the configured property.')
        room=rooms[0]
        currency=prop.get('currency')
        if not isinstance(currency,str) or len(currency)!=3:raise Beds24Error('Property currency is missing.')
        if type(room.get('qty')) is not int or room['qty']<0:raise Beds24Error('Room quantity is invalid.')
        return {'property_id':property_id,'property_name':prop.get('name'),'room_id':room_id,
            'room_name':room.get('name'),'currency':currency,'room_capacity':room['qty'],
            'max_guests':room.get('maxPeople')}

    def calendar(self,room_id,start,end):
        data=self.request('GET','/inventory/rooms/calendar',params={'roomId':room_id,
            'startDate':start.isoformat(),'endDate':end.isoformat(),'includeNumAvail':'true',
            'includePrices':'true','includeMinStay':'true','includeMaxStay':'true','includeOverride':'true','includeMultiplier':'true'})
        matches=[r for r in data if isinstance(r,dict) and r.get('roomId')==room_id]
        if len(matches)!=1 or not isinstance(matches[0].get('calendar'),list):raise Beds24Error('Room calendar is unavailable.')
        days={}
        try:
            for row in matches[0]['calendar']:
                first,last=date.fromisoformat(row['from']),date.fromisoformat(row['to'])
                if last<first:raise ValueError()
                # Intersect provider ranges with the bounded user request.
                first=max(first,start);last=min(last,end)
                while first<=last:
                    if first.isoformat() in days:raise ValueError()
                    if type(row.get('numAvail')) is not int:raise ValueError()
                    price=money(row['price1']) if row.get('price1') is not None else None
                    days[first.isoformat()]={'date':first.isoformat(),'available_rooms':row['numAvail'],
                        'nightly_price':str(price) if price is not None else None,'override':row.get('override','none'),
                        'min_stay':row.get('minStay'),'max_stay':row.get('maxStay'),'multiplier':row.get('multiplier',1)}
                    first+=timedelta(days=1)
            if len(days)!=(end-start).days+1:raise ValueError()
        except (KeyError,ValueError,TypeError):raise Beds24Error('Beds24 returned an incomplete or invalid room calendar.') from None
        return [days[key] for key in sorted(days)]

    def offers(self,room_id,arrival,departure,adults):
        data=self.request('GET','/inventory/rooms/offers',params={'roomId':room_id,
            'arrival':arrival.isoformat(),'departure':departure.isoformat(),'numAdults':adults})
        matches=[r for r in data if isinstance(r,dict) and r.get('roomId')==room_id]
        if not matches:return []
        if len(matches)!=1 or not isinstance(matches[0].get('offers'),list):raise Beds24Error('Beds24 returned invalid room offers.')
        result=[]
        try:
            for offer in matches[0]['offers']:
                if type(offer.get('offerId')) is not int or type(offer.get('unitsAvailable')) is not int:raise ValueError()
                result.append({'offer_id':offer['offerId'],'name':offer.get('offerName'),
                    'total_per_room':str(money(offer['price'])),'available_rooms':offer['unitsAvailable']})
        except (ValueError,TypeError,KeyError,AttributeError):raise Beds24Error('Beds24 returned an invalid room quote.') from None
        return result

    def update_calendar(self,room_id,start,end,price,available):
        # No automatic retry: a write with an ambiguous response must be re-read.
        return self.request('POST','/inventory/rooms/calendar',json=[{'roomId':room_id,'calendar':[
            {'from':start.isoformat(),'to':end.isoformat(),'price1':float(price),'numAvail':available}]}])


_shared=None
_shared_lock=threading.Lock()
def get_client():
    global _shared
    token=os.getenv('BEDS24_REFRESH_TOKEN','')
    with _shared_lock:
        if _shared is None or _shared._refresh!=token:
            if _shared is not None:_shared.close()
            _shared=Beds24Client(token)
        return _shared
