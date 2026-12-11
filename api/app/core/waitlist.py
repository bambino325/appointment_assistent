"""Lista čekanja: upis, ponude slobodnih termina po redu upisa i prihvatanje ponude.

Ponuda je hold koji traje `waitlist_offer_ttl` i potvrđuje se tokenom iz mejla. Ko ne prihvati
na vreme ispada sa liste (`expire_holds`). Upisi samo sa telefonom ne dobijaju ponude jer SMS
kanal još ne postoji. Periodično pozivanje radi worker.
"""

import re
from datetime import date, datetime, time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.availability import TimePreference, find_available_slots, require_aware, utc_now
from app.core.booking import (
    BookingResult,
    appointment_hold_by_token,
    confirm_booking,
    expire_holds,
    hold_offer,
    normalize_phone,
)
from app.core.errors import InvalidInput, NotAuthorized, NotFound, SlotUnavailable
from app.core.settings_store import load_booking_settings
from app.models import (
    Appointment,
    Employee,
    Service,
    WaitlistEntry,
    WaitlistStatus,
)
from app.notifications import queue_waitlist_offer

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


def expire_past_entries(session: Session, now: datetime | None = None) -> int:
    """Upisi čiji je poslednji datum prošao više ne čekaju."""
    now = require_aware(now, "now") if now is not None else utc_now()
    today = now.astimezone(load_booking_settings(session).tz).date()
    result = session.execute(
        update(WaitlistEntry)
        .where(WaitlistEntry.status == WaitlistStatus.waiting, WaitlistEntry.date_to < today)
        .values(status=WaitlistStatus.expired)
    )
    return result.rowcount


def offer_free_slots(session: Session, now: datetime | None = None) -> list[WaitlistEntry]:
    """Po redu upisa svakom ko čeka drži najraniji odgovarajući slot i stavlja mejl u outbox.

    Van dozvoljenih sati ne radi ništa, jer bi noćna ponuda istekla nepročitana.
    """
    now = require_aware(now, "now") if now is not None else utc_now()
    settings = load_booking_settings(session)
    local_now = now.astimezone(settings.tz)
    if not settings.waitlist_offer_from <= local_now.hour < settings.waitlist_offer_until:
        return []

    expire_holds(session, now)
    last_day = (now + settings.max_advance_delta).astimezone(settings.tz).date()
    entries = session.scalars(
        select(WaitlistEntry)
        .where(
            WaitlistEntry.status == WaitlistStatus.waiting,
            WaitlistEntry.contact_email.is_not(None),
            WaitlistEntry.date_to >= local_now.date(),
            WaitlistEntry.date_from <= last_day,
        )
        .order_by(WaitlistEntry.created_at, WaitlistEntry.id)
        .with_for_update(skip_locked=True)
    ).all()

    offered: list[WaitlistEntry] = []
    for entry in entries:
        try:
            slots = find_available_slots(
                session,
                entry.service_id,
                entry.employee_id,
                max(entry.date_from, local_now.date()),
                min(entry.date_to, last_day),
                pref=_preference(entry),
                limit=1,
                now=now,
                settings=settings,
            )
            if not slots:
                continue
            hold = hold_offer(
                session,
                entry.service_id,
                slots[0].employee_id,
                slots[0].start_at,
                settings.waitlist_offer_ttl_delta,
                now,
            )
        except (NotFound, InvalidInput, SlotUnavailable):
            continue  # usluga/frizer više nije u ponudi ili je slot upravo zauzet
        entry.status = WaitlistStatus.offered
        entry.offered_appointment_id = hold.appointment.id
        entry.offer_expires_at = hold.appointment.hold_expires_at
        session.flush()
        queue_waitlist_offer(session, entry, hold.appointment, hold.management_token, settings.tz, now)
        offered.append(entry)
    return offered


def find_offer(
    session: Session, token: str, now: datetime | None = None
) -> tuple[WaitlistEntry, Appointment]:
    """Važeća ponuda za token iz mejla; istekla i iskorišćena daju istu grešku."""
    now = require_aware(now, "now") if now is not None else utc_now()
    appt = appointment_hold_by_token(session, token)
    entry = None
    if appt is not None and appt.hold_expires_at is not None and appt.hold_expires_at > now:
        entry = session.scalar(
            select(WaitlistEntry).where(
                WaitlistEntry.offered_appointment_id == appt.id,
                WaitlistEntry.status == WaitlistStatus.offered,
            )
        )
    if appt is None or entry is None:
        raise NotAuthorized("Ponuda je istekla ili je već iskorišćena")
    return entry, appt


def accept_offer(session: Session, token: str, now: datetime | None = None) -> BookingResult:
    """Pretvara ponuđeni hold u potvrđen termin sa podacima iz upisa na listu."""
    now = require_aware(now, "now") if now is not None else utc_now()
    entry, appt = find_offer(session, token, now)
    result = confirm_booking(
        session,
        appt.id,
        entry.contact_name or "",
        entry.contact_email,
        entry.contact_phone,
        now=now,
        offer_token=token.strip(),
    )
    entry.status = WaitlistStatus.accepted
    entry.offer_expires_at = None
    session.flush()
    return result


def _preference(entry: WaitlistEntry) -> TimePreference | None:
    raw = entry.time_pref or {}
    not_before, not_after = raw.get("not_before"), raw.get("not_after")
    if not (not_before or not_after):
        return None
    return TimePreference(
        time.fromisoformat(not_before) if not_before else None,
        time.fromisoformat(not_after) if not_after else None,
    )
