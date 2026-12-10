"""Hold, potvrda, otkazivanje i pomeranje termina.

Funkcije rade `flush()` ali NE komituju: pozivalac komituje (jedan poziv = jedna transakcija).
Zaštitu od duplih rezervacija na kraju garantuje EXCLUDE constraint u bazi.
"""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.availability import find_available_slots, require_aware, utc_now
from app.core.errors import (
    HoldExpired,
    InvalidInput,
    InvalidState,
    NotAuthorized,
    SlotUnavailable,
    TooLateToChange,
)
from app.core.settings_store import load_booking_settings
from app.models import (
    Appointment,
    AppointmentStatus,
    BookedVia,
    NotifyVia,
    Service,
)
from app.notifications import queue_barber_email

DEFAULT_COUNTRY_CODE = "381"  # lokalni brojevi (06x...) se tumače kao srpski
_REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # bez O/0/I/1
_EXCLUSION_VIOLATION = "23P01"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")


@dataclass(frozen=True)
class BookingResult:
    appointment: Appointment
    management_token: str  # u čistom obliku samo ovde; u bazi je samo heš


def expire_holds(session: Session, now: datetime, employee_id: int | None = None) -> int:
    """Briše hold-ove kojima je istekao rok (EXCLUDE ih inače i dalje broji)."""
    stmt = delete(Appointment).where(
        Appointment.status == AppointmentStatus.held, Appointment.hold_expires_at <= now
    )
    if employee_id is not None:
        stmt = stmt.where(Appointment.employee_id == employee_id)
    count = session.execute(stmt).rowcount
    session.flush()
    return count


def hold_slot(
    session: Session,
    service_id: int,
    employee_id: int,
    start_at: datetime,
    booked_via: BookedVia = BookedVia.web,
    now: datetime | None = None,
) -> Appointment:
    """Privremeno rezerviše slot (status `held`) dok mušterija ne potvrdi."""
    now = require_aware(now, "now") if now is not None else utc_now()
    start_at = require_aware(start_at, "start_at")
    settings = load_booking_settings(session)

    expire_holds(session, now, employee_id)
    return _insert_appointment(
        session,
        service_id=service_id,
        employee_id=employee_id,
        start_at=start_at,
        status=AppointmentStatus.held,
        booked_via=booked_via,
        now=now,
        hold_expires_at=now + settings.hold_ttl_delta,
    )


def confirm_booking(
    session: Session,
    hold_id: int,
    name: str,
    email: str | None = None,
    phone: str | None = None,
    now: datetime | None = None,
) -> BookingResult:
    now = require_aware(now, "now") if now is not None else utc_now()
    name = (name or "").strip()
    email = (email or "").strip() or None
    phone = normalize_phone(phone)
    if not name or len(name) > 200:
        raise InvalidInput("Ime je obavezno (najviše 200 karaktera)")
    if email is not None and not _EMAIL_RE.match(email):
        raise InvalidInput("Email adresa nije ispravna")
    if email is None and phone is None:
        raise InvalidInput("Potreban je email ili telefon")

    appt = session.get(Appointment, hold_id, with_for_update=True)
    if appt is None:
        raise HoldExpired("Rezervacija ne postoji ili je istekla, izaberite termin ponovo")
    if appt.status != AppointmentStatus.held:
        raise InvalidState("Ovaj termin je već potvrđen ili otkazan")
    if appt.hold_expires_at is None or appt.hold_expires_at <= now:
        raise HoldExpired("Rezervacija je istekla, izaberite termin ponovo")

    token, token_hash = _issue_token()
    appt.customer_name = name
    appt.customer_email = email
    appt.customer_phone = phone
    appt.notify_via = NotifyVia.email if email else NotifyVia.sms
    appt.management_token_hash = token_hash
    appt.status = AppointmentStatus.confirmed
    appt.hold_expires_at = None
    session.flush()
    return BookingResult(appt, token)


def authorize_by_token(session: Session, booking_reference: str, token: str) -> Appointment:
    """Vraća termin ako je management token ispravan; inače uvek ista greška."""
    appt = session.scalar(
        select(Appointment).where(
            Appointment.booking_reference == (booking_reference or "").strip().upper()
        )
    )
    given_hash = hashlib.sha256((token or "").encode()).hexdigest()
    stored_hash = appt.management_token_hash if appt is not None else None
    if appt is None or stored_hash is None or not hmac.compare_digest(given_hash, stored_hash):
        raise NotAuthorized("Neispravna referenca ili token")
    return appt


def appointment_by_token(session: Session, token: str) -> Appointment:
    """Termin za management token iz linka (token je dovoljan, referenca nije potrebna).

    Token je 256-bitni nasumičan niz, pa pretraga po hešu ne otkriva ništa korisno napadaču.
    """
    given_hash = hashlib.sha256((token or "").strip().encode()).hexdigest()
    appt = session.scalar(
        select(Appointment).where(Appointment.management_token_hash == given_hash)
    )
    if appt is None:
        raise NotAuthorized("Neispravan ili istekao link")
    return appt


def cancel_booking(
    session: Session,
    appointment: Appointment,
    now: datetime | None = None,
    enforce_cutoff: bool = True,
) -> Appointment:
    """Otkazuje potvrđen termin i obaveštava frizera. `enforce_cutoff=False` je za osoblje."""
    now = require_aware(now, "now") if now is not None else utc_now()
    session.refresh(appointment, with_for_update=True)
    _require_changeable(session, appointment, now, enforce_cutoff)
    appointment.status = AppointmentStatus.cancelled
    session.flush()
    queue_barber_email(session, appointment, load_booking_settings(session).tz)
    return appointment


def reschedule_booking(
    session: Session,
    appointment: Appointment,
    new_start_at: datetime,
    new_employee_id: int | None = None,
    now: datetime | None = None,
    enforce_cutoff: bool = True,
) -> BookingResult:
    """Otkazuje stari termin i pravi novi (nova referenca i token) u istoj transakciji.

    Ako novi slot nije slobodan, stari termin ostaje nepromenjen.
    """
    now = require_aware(now, "now") if now is not None else utc_now()
    new_start_at = require_aware(new_start_at, "new_start_at")
    session.refresh(appointment, with_for_update=True)
    _require_changeable(session, appointment, now, enforce_cutoff)
    employee_id = new_employee_id or appointment.employee_id

    try:
        with session.begin_nested():
            # Prvo oslobađamo stari slot da se novi može preklopiti sa njim.
            appointment.status = AppointmentStatus.cancelled
            session.flush()
            expire_holds(session, now, employee_id)
            token, token_hash = _issue_token()
            new = _insert_appointment(
                session,
                service_id=appointment.service_id,
                employee_id=employee_id,
                start_at=new_start_at,
                status=AppointmentStatus.confirmed,
                booked_via=appointment.booked_via,
                now=now,
                customer_name=appointment.customer_name,
                customer_email=appointment.customer_email,
                customer_phone=appointment.customer_phone,
                notify_via=appointment.notify_via,
                price_snapshot=appointment.price_snapshot,
                management_token_hash=token_hash,
                rescheduled_from_id=appointment.id,
            )
    except SlotUnavailable:
        session.refresh(appointment)  # savepoint je vraćen, stari termin je i dalje potvrđen
        raise
    queue_barber_email(session, appointment, load_booking_settings(session).tz, moved_to=new)
    return BookingResult(new, token)


def _require_changeable(
    session: Session, appointment: Appointment, now: datetime, enforce_cutoff: bool
) -> None:
    if appointment.status != AppointmentStatus.confirmed:
        raise InvalidState("Samo potvrđen termin može da se otkaže ili pomeri")
    if enforce_cutoff:
        cutoff = load_booking_settings(session).cancel_cutoff_delta
        if now > appointment.start_at - cutoff:
            minutes = int(cutoff.total_seconds() // 60)
            raise TooLateToChange(
                f"Termin se može menjati najkasnije {minutes} minuta pre početka"
            )


def _insert_appointment(
    session: Session,
    *,
    service_id: int,
    employee_id: int,
    start_at: datetime,
    status: AppointmentStatus,
    booked_via: BookedVia,
    now: datetime,
    hold_expires_at: datetime | None = None,
    price_snapshot=None,
    **fields,
) -> Appointment:
    """Proverava da je slot slobodan (isto kao pretraga), pa upisuje termin.

    Konačnu reč ima EXCLUDE constraint: konkurentan upis istog slota pada na njemu.
    """
    settings = load_booking_settings(session)
    local_day = start_at.astimezone(settings.tz).date()
    slots = find_available_slots(
        session, service_id, employee_id, local_day, local_day, now=now, settings=settings
    )
    slot = next((s for s in slots if s.start_at == start_at), None)
    if slot is None:
        raise SlotUnavailable("Termin nije dostupan")

    service = session.get(Service, service_id)
    assert service is not None  # find_available_slots je to već proverio
    appt = Appointment(
        booking_reference=_new_reference(session),
        employee_id=employee_id,
        service_id=service_id,
        price_snapshot=price_snapshot if price_snapshot is not None else service.price,
        duration_snapshot=service.duration_minutes,
        booked_via=booked_via,
        start_at=slot.start_at,
        end_at=slot.end_at,
        blocked_until=slot.blocked_until,
        status=status,
        hold_expires_at=hold_expires_at,
        **fields,
    )
    try:
        with session.begin_nested():
            session.add(appt)
            session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == _EXCLUSION_VIOLATION:
            raise SlotUnavailable("Termin je upravo zauzet") from exc
        raise
    return appt


def _new_reference(session: Session) -> str:
    for _ in range(10):
        reference = "TC-" + "".join(secrets.choice(_REFERENCE_ALPHABET) for _ in range(6))
        exists = session.scalar(
            select(Appointment.id).where(Appointment.booking_reference == reference)
        )
        if exists is None:
            return reference
    raise RuntimeError("Nije moguće generisati jedinstvenu referencu")


def _issue_token() -> tuple[str, str]:
    """Visoko-entropijski token pa je običan SHA-256 dovoljan (nije lozinka)."""
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def normalize_phone(phone: str | None) -> str | None:
    if phone is None or not phone.strip():
        return None
    digits = re.sub(r"[\s().-]", "", phone.strip())
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    elif digits.startswith("0"):
        digits = f"+{DEFAULT_COUNTRY_CODE}{digits[1:]}"
    if not _E164_RE.match(digits):
        raise InvalidInput("Broj telefona nije ispravan (npr. +38164 123 4567)")
    return digits
