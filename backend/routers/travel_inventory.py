"""Persistent editable demo flights, with authenticated, versioned updates."""
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, AwareDatetime, field_validator, model_validator
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth import current_admin
from database import get_db
from models import TravelFlight

router = APIRouter(prefix="/travel-inventory", tags=["own travel inventory"], dependencies=[Depends(current_admin)])


class FlightInput(BaseModel):
    flight_number: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9-]+$")
    origin: str = Field(pattern=r"^[A-Z]{3}$")
    destination: str = Field(pattern=r"^[A-Z]{3}$")
    departure_at: AwareDatetime
    ticket_price: Decimal = Field(ge=0, le=1000000000, max_digits=12, decimal_places=2, allow_inf_nan=False)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    available_seats: int = Field(strict=True, ge=0, le=100000)

    @field_validator("departure_at")
    @classmethod
    def future_departure(cls, value):
        if value <= datetime.now(timezone.utc):
            raise ValueError("Departure must be in the future.")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    @model_validator(mode="after")
    def different_airports(self):
        if self.origin == self.destination:
            raise ValueError("Origin and destination must differ.")
        return self


class FlightUpdate(FlightInput):
    version: int = Field(strict=True, ge=1)


def output(flight):
    return {"id": flight.id, "flight_number": flight.flight_number, "origin": flight.origin,
        "destination": flight.destination, "departure_at": flight.departure_at.isoformat()+"Z",
        "ticket_price": f"{Decimal(flight.price_minor)/100:.2f}", "currency": flight.currency,
        "available_seats": flight.available_seats, "version": flight.version,
        "updated_at": flight.updated_at.isoformat()+"Z", "demo_inventory": True}


def values(body):
    result = body.model_dump(exclude={"version", "ticket_price"})
    result["price_minor"] = int(body.ticket_price * 100)
    return result


@router.get("")
def list_flights(db: Session = Depends(get_db)):
    return [output(f) for f in db.query(TravelFlight).order_by(TravelFlight.id).all()]


@router.post("", status_code=201)
def create(body: FlightInput, db: Session = Depends(get_db)):
    row = TravelFlight(**values(body))
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A flight with this number already exists.") from None
    db.refresh(row)
    return output(row)


@router.put("/{flight_id}")
def edit(flight_id: int, body: FlightUpdate, db: Session = Depends(get_db)):
    try:
        changed = db.execute(update(TravelFlight).where(TravelFlight.id == flight_id,
            TravelFlight.version == body.version).values(**values(body), version=TravelFlight.version+1,
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None))).rowcount
        if changed != 1:
            db.rollback()
            if db.get(TravelFlight, flight_id) is None:
                raise HTTPException(404, "Flight not found.")
            raise HTTPException(409, "This flight changed in another tab. Reload the inventory before editing again.")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A flight with this number already exists.") from None
    db.expire_all()
    return output(db.get(TravelFlight, flight_id))
