"""Lista čekanja: upis mušterije (ponude i istek rade se u fazi 5, worker)."""

import re
from datetime import date

from sqlalchemy.orm import Session

from app.core.availability import TimePreference
from app.core.booking import normalize_phone
from app.core.errors import InvalidInput, NotFound
from app.models import Employee, Service, WaitlistEntry

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def join_waitlist(
    session: Session,
    service_id: int,
    date_from: date,
    date_to: date,
    name: str,
    email: str | None = None,
    phone: str | None = None,
    employee_id: int | None = None,
    pref: TimePreference | None = None,
) -> WaitlistEntry:
    name = (name or "").strip()
    email = (email or "").strip() or None
    phone = normalize_phone(phone)
    if not name:
        raise InvalidInput("Ime je obavezno")
    if email is not None and not _EMAIL_RE.match(email):
        raise InvalidInput("Email adresa nije ispravna")
    if email is None and phone is None:
        raise InvalidInput("Potreban je email ili telefon")
    if date_to < date_from:
        raise InvalidInput("date_to ne sme biti pre date_from")
    service = session.get(Service, service_id)
    if service is None or not service.active:
        raise NotFound("Usluga ne postoji ili nije aktivna")
    if employee_id is not None and session.get(Employee, employee_id) is None:
        raise NotFound("Frizer ne postoji")

    entry = WaitlistEntry(
        service_id=service_id,
        employee_id=employee_id,
        date_from=date_from,
        date_to=date_to,
        time_pref=(
            {
                "not_before": pref.not_before.strftime("%H:%M") if pref.not_before else None,
                "not_after": pref.not_after.strftime("%H:%M") if pref.not_after else None,
            }
            if pref
            else None
        ),
        contact_name=name,
        contact_email=email,
        contact_phone=phone,
    )
    session.add(entry)
    session.flush()
    return entry

