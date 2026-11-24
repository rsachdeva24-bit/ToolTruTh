"""Read the configured Beds24 room and quote; never changes inventory or bookings."""
import json
import sys
from pathlib import Path
from datetime import datetime,timedelta,timezone
from dotenv import load_dotenv

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[1]/'.env')
from gateway.beds24 import Stay,configured_ids,snapshot
from integrations.beds24 import get_client,Beds24Error


def main():
    try:
        _,room=configured_ids()
        start=(datetime.now(timezone.utc)+timedelta(days=7)).date()
        stay=Stay(room_id=room,arrival=start,departure=start+timedelta(days=2))
        data=snapshot(get_client(),stay)
        print(json.dumps({key:data[key] for key in ['property_id','room_id','currency','arrival','departure','available_rooms','total_per_room','bookable_offer']}))
        print('Read-only Beds24 connection verified. No prices, availability or bookings changed.')
        return 0
    except Beds24Error as exc:
        print(f'Beds24 verification failed: {exc}')
        return 1


if __name__=='__main__':raise SystemExit(main())
