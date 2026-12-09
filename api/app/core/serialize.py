"""Zajednički oblik rezervacije za MCP alate i web rute (sva vremena su lokalna, ISO sa pomakom)."""

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import Appointment, Employee, Service


def local_iso(value: datetime, tz) -> str:
    return value.astimezone(tz).isoformat(timespec="minutes")


def booking_dict(appt: Appointment, session: Session, tz, with_customer: bool = False) -> dict[str, Any]:
    service = session.get(Service, appt.service_id)
    barber = session.get(Employee, appt.employee_id)
    data: dict[str, Any] = {
        "booking_reference": appt.booking_reference,
        "status": appt.status.value,
        "service": service.name if service else None,
        "barber": barber.first_name if barber else None,
        "start_at": local_iso(appt.start_at, tz),
        "ends_at": local_iso(appt.end_at, tz),
        "weekday": appt.start_at.astimezone(tz).strftime("%A"),
        "price_eur": float(appt.price_snapshot),
    }
    if with_customer:
        data["customer_name"] = appt.customer_name
        data["customer_email"] = appt.customer_email
        data["customer_phone"] = appt.customer_phone
    return data
