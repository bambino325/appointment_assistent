"""Javne rute sajta: katalog usluga i upravljanje rezervacijom preko linka (bez LLM-a).

Autorizacija je sam management token iz linka. Greške booking core-a se pretvaraju u HTTP
statuse u `app/main.py`.
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core import catalog
from app.core.availability import TimePreference, find_available_slots, utc_now
from app.core.booking import appointment_by_token, cancel_booking, reschedule_booking
from app.core.errors import InvalidInput
from app.core.serialize import booking_dict, local_iso
from app.core.settings_store import load_booking_settings
from app.db import get_db, get_session_factory
from app.models import AppointmentStatus, Employee
from app.notifications import queue_booking_email, send_pending

log = logging.getLogger(__name__)
router = APIRouter(tags=["public"])

MAX_RANGE_DAYS = 31
DEFAULT_RANGE_DAYS = 14
MAX_SLOTS = 600  # sirovo, pre svođenja na jedan slot po vremenu


def get_now() -> datetime:
    return utc_now()


class RescheduleIn(BaseModel):
    start_at: datetime
    barber_id: int | None = None


@router.get("/services")
def services(db: Session = Depends(get_db)) -> dict[str, Any]:
    return {
        "services": [
            {
                "id": x.id,
                "name": x.name,
                "description": x.description,
                "duration_minutes": x.duration_minutes,
                "price_eur": float(x.price),
            }
            for x in catalog.list_services(db)
        ]
    }


@router.get("/manage/{token}")
def get_managed_booking(
    token: str, db: Session = Depends(get_db), now: datetime = Depends(get_now)
) -> dict[str, Any]:
    appt = appointment_by_token(db, token)
    return _view(db, appt, now)


@router.get("/manage/{token}/slots")
def reschedule_slots(
    token: str,
    date_from: date | None = None,
    date_to: date | None = None,
    barber_id: int | None = None,
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
) -> dict[str, Any]:
    appt = appointment_by_token(db, token)
    settings = load_booking_settings(db)
    start_day = date_from or now.astimezone(settings.tz).date()
    end_day = date_to or start_day + timedelta(days=DEFAULT_RANGE_DAYS)
    if end_day < start_day or (end_day - start_day).days > MAX_RANGE_DAYS:
        raise InvalidInput(f"Raspon mora biti između 0 i {MAX_RANGE_DAYS} dana")
    slots = find_available_slots(
        db,
        appt.service_id,
        barber_id,
        start_day,
        end_day,
        pref=TimePreference(None, None),
        limit=MAX_SLOTS,
        now=now,
        settings=settings,
    )
    # Za pomeranje je bitno vreme: za isti početak pokazujemo jednog frizera (prvog slobodnog).
    by_start: dict[datetime, Any] = {}
    for slot in slots:
        by_start.setdefault(slot.start_at, slot)
    slots = sorted(by_start.values(), key=lambda slot: slot.start_at)
    names = {e.id: e.first_name for e in db.query(Employee).filter(Employee.id.in_({s.employee_id for s in slots}))}
    return {
        "slots": [
            {
                "barber_id": s.employee_id,
                "barber": names[s.employee_id],
                "start_at": local_iso(s.start_at, settings.tz),
                "ends_at": local_iso(s.end_at, settings.tz),
            }
            for s in slots
        ]
    }


@router.post("/manage/{token}/cancel")
def cancel(
    token: str, db: Session = Depends(get_db), now: datetime = Depends(get_now)
) -> dict[str, Any]:
    appt = appointment_by_token(db, token)
    cancel_booking(db, appt, now=now)
    db.commit()
    return _view(db, appt, now)


@router.post("/manage/{token}/reschedule")
def reschedule(
    token: str,
    body: RescheduleIn,
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    appt = appointment_by_token(db, token)
    settings = load_booking_settings(db)
    start = body.start_at if body.start_at.tzinfo else body.start_at.replace(tzinfo=settings.tz)
    result = reschedule_booking(db, appt, start, body.barber_id, now=now)
    queue_booking_email(db, result.appointment, result.management_token, settings.tz, rescheduled=True)
    db.commit()
    _deliver_outbox(factory)
    manage_url = f"{get_settings().web_base_url.rstrip('/')}/booking/{result.management_token}"
    return {**_view(db, result.appointment, now), "manage_url": manage_url}


def _view(db: Session, appt, now: datetime) -> dict[str, Any]:
    settings = load_booking_settings(db)
    data = booking_dict(appt, db, settings.tz)
    data["customer_name"] = appt.customer_name
    data["can_change"] = (
        appt.status == AppointmentStatus.confirmed
        and now <= appt.start_at - settings.cancel_cutoff_delta
    )
    data["cutoff_minutes"] = settings.cancel_cutoff
    return data


def _deliver_outbox(factory: sessionmaker[Session]) -> None:
    """Best effort: mejl treba odmah da ode (worker dolazi u fazi 5)."""
    try:
        with factory() as session:
            send_pending(session)
            session.commit()
    except Exception:  # noqa: BLE001
        log.exception("Slanje obaveštenja nije uspelo")
