"""Poslovi osoblja (panel): raspored, no-show, otkazivanje, radno vreme i odsustva.

Kao i ostatak core-a: funkcije rade `flush()`, a komituje pozivalac.
Izmena radnog vremena ili odsustva nikad sama ne otkazuje termine, samo vraća pogođene.
"""

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.availability import local_to_utc, require_aware, utc_now
from app.core.booking import cancel_booking
from app.core.errors import InvalidInput, InvalidState, NotFound
from app.core.settings_store import load_booking_settings
from app.models import (
    Appointment,
    AppointmentStatus,
    Employee,
    EmployeeTimeOff,
    EmployeeWorkingHours,
    Role,
)
from app.notifications import queue_cancellation_email

# Hold-ovi su prolazni, a otkazani termini ne zauzimaju raspored.
SCHEDULE_STATUSES = (
    AppointmentStatus.confirmed,
    AppointmentStatus.completed,
    AppointmentStatus.no_show,
)

Interval = tuple[int, time, time]  # (dan u nedelji 0 = ponedeljak, početak, kraj)


def get_barber(session: Session, employee_id: int) -> Employee:
    employee = session.get(Employee, employee_id)
    if employee is None or employee.role != Role.barber:
        raise NotFound("Frizer ne postoji")
    return employee


def _window(session: Session, date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """Lokalni datumi (oba uključena) kao UTC raspon [početak, kraj)."""
    tz = load_booking_settings(session).tz
    lo = local_to_utc(date_from, time(0, 0), tz, strict=False)
    hi = local_to_utc(date_to + timedelta(days=1), time(0, 0), tz, strict=False)
    assert lo is not None and hi is not None
    return lo, hi


def schedule(
    session: Session, employee_ids: Sequence[int], date_from: date, date_to: date
) -> tuple[list[Appointment], list[EmployeeTimeOff]]:
    """Termini i odsustva zadatih frizera u rasponu lokalnih datuma."""
    lo, hi = _window(session, date_from, date_to)
    appointments = session.scalars(
        select(Appointment)
        .where(
            Appointment.employee_id.in_(employee_ids),
            Appointment.status.in_(SCHEDULE_STATUSES),
            Appointment.start_at >= lo,
            Appointment.start_at < hi,
        )
        .order_by(Appointment.start_at, Appointment.employee_id)
    ).all()
    time_off = session.scalars(
        select(EmployeeTimeOff)
        .where(
            EmployeeTimeOff.employee_id.in_(employee_ids),
            EmployeeTimeOff.start_at < hi,
            EmployeeTimeOff.end_at > lo,
        )
        .order_by(EmployeeTimeOff.start_at)
    ).all()
    return list(appointments), list(time_off)


def _get_appointment(session: Session, appointment_id: int) -> Appointment:
    appt = session.get(Appointment, appointment_id, with_for_update=True)
    if appt is None or appt.status == AppointmentStatus.held:
        raise NotFound("Termin ne postoji")
    return appt


def mark_no_show(session: Session, appointment_id: int, now: datetime | None = None) -> Appointment:
    now = require_aware(now, "now") if now is not None else utc_now()
    appt = _get_appointment(session, appointment_id)
    if appt.status not in (AppointmentStatus.confirmed, AppointmentStatus.completed):
        raise InvalidState("Samo potvrđen ili završen termin može da se označi kao nedolazak")
    if appt.start_at > now:
        raise InvalidState("Termin još nije počeo")
    appt.status = AppointmentStatus.no_show
    session.flush()
    return appt


def cancel_by_staff(
    session: Session, appointment_id: int, now: datetime | None = None
) -> tuple[Appointment, bool]:
    """Otkazivanje iz panela: bez roka za otkazivanje, mušterija dobija mejl ako ga ima.

    Vraća termin i da li je mejl mušteriji stavljen u outbox (ako nije, treba je pozvati).
    """
    now = require_aware(now, "now") if now is not None else utc_now()
    appt = _get_appointment(session, appointment_id)
    if appt.end_at <= now:
        raise InvalidState("Termin je već prošao")
    cancel_booking(session, appt, now=now, enforce_cutoff=False)
    queued = queue_cancellation_email(session, appt, load_booking_settings(session).tz)
    return appt, queued is not None


def upcoming_appointments(
    session: Session, employee_id: int, now: datetime | None = None
) -> list[Appointment]:
    """Potvrđeni termini frizera koji još nisu završeni."""
    now = require_aware(now, "now") if now is not None else utc_now()
    return list(
        session.scalars(
            select(Appointment)
            .where(
                Appointment.employee_id == employee_id,
                Appointment.status == AppointmentStatus.confirmed,
                Appointment.end_at > now,
            )
            .order_by(Appointment.start_at)
        )
    )


def working_hours(session: Session, employee_id: int) -> list[EmployeeWorkingHours]:
    return list(
        session.scalars(
            select(EmployeeWorkingHours)
            .where(EmployeeWorkingHours.employee_id == employee_id)
            .order_by(EmployeeWorkingHours.weekday, EmployeeWorkingHours.start_time)
        )
    )


def _validate_intervals(intervals: Sequence[Interval]) -> None:
    by_day: dict[int, list[tuple[time, time]]] = defaultdict(list)
    for weekday, start, end in intervals:
        if not 0 <= weekday <= 6:
            raise InvalidInput("Dan u nedelji mora biti od 0 (ponedeljak) do 6 (nedelja)")
        if start.tzinfo is not None or end.tzinfo is not None:
            raise InvalidInput("Radno vreme se unosi bez vremenske zone (lokalno vreme salona)")
        if end <= start:
            raise InvalidInput("Kraj intervala mora biti posle početka")
        by_day[weekday].append((start, end))
    for day_intervals in by_day.values():
        day_intervals.sort()
        for (_, previous_end), (next_start, _) in zip(day_intervals, day_intervals[1:]):
            # Spojeni intervali nisu dozvoljeni: termin ne može da pređe iz jednog u drugi.
            if next_start <= previous_end:
                raise InvalidInput("Intervali istog dana ne smeju da se preklapaju ili dodiruju")


def replace_working_hours(
    session: Session,
    employee_id: int,
    intervals: Sequence[Interval],
    now: datetime | None = None,
) -> list[Appointment]:
    """Zamenjuje celu nedelju. Vraća buduće termine koji više ne staju u radno vreme."""
    now = require_aware(now, "now") if now is not None else utc_now()
    get_barber(session, employee_id)
    _validate_intervals(intervals)
    session.execute(
        delete(EmployeeWorkingHours).where(EmployeeWorkingHours.employee_id == employee_id)
    )
    session.add_all(
        EmployeeWorkingHours(
            employee_id=employee_id, weekday=weekday, start_time=start, end_time=end
        )
        for weekday, start, end in intervals
    )
    session.flush()

    tz = load_booking_settings(session).tz

    def fits(appt: Appointment) -> bool:
        day = appt.start_at.astimezone(tz).date()
        for weekday, start, end in intervals:
            if weekday != day.weekday():
                continue
            lo = local_to_utc(day, start, tz, strict=False)
            hi = local_to_utc(day, end, tz, strict=False)
            assert lo is not None and hi is not None
            if lo <= appt.start_at and appt.end_at <= hi:
                return True
        return False

    return [a for a in upcoming_appointments(session, employee_id, now) if not fits(a)]


def add_time_off(
    session: Session,
    employee_id: int,
    start_at: datetime,
    end_at: datetime,
    reason: str | None = None,
    now: datetime | None = None,
) -> tuple[EmployeeTimeOff, list[Appointment]]:
    """Upisuje odsustvo i vraća buduće termine koji se sa njim preklapaju."""
    now = require_aware(now, "now") if now is not None else utc_now()
    start_at = require_aware(start_at, "start_at")
    end_at = require_aware(end_at, "end_at")
    get_barber(session, employee_id)
    if end_at <= start_at:
        raise InvalidInput("Kraj odsustva mora biti posle početka")
    item = EmployeeTimeOff(
        employee_id=employee_id,
        start_at=start_at,
        end_at=end_at,
        reason=(reason or "").strip() or None,
    )
    session.add(item)
    session.flush()
    conflicts = [
        a
        for a in upcoming_appointments(session, employee_id, now)
        if a.start_at < end_at and start_at < a.end_at
    ]
    return item, conflicts


def upcoming_time_off(
    session: Session, employee_id: int, now: datetime | None = None
) -> list[EmployeeTimeOff]:
    now = require_aware(now, "now") if now is not None else utc_now()
    return list(
        session.scalars(
            select(EmployeeTimeOff)
            .where(EmployeeTimeOff.employee_id == employee_id, EmployeeTimeOff.end_at > now)
            .order_by(EmployeeTimeOff.start_at)
        )
    )


def delete_time_off(session: Session, time_off_id: int) -> None:
    item = session.get(EmployeeTimeOff, time_off_id)
    if item is None:
        raise NotFound("Odsustvo ne postoji")
    session.delete(item)
    session.flush()
