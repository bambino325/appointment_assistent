"""Računanje slobodnih termina. Jedino mesto gde se računa dostupnost (ne AI model)."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import InvalidInput, NotFound
from app.core.settings_store import BookingSettings, load_booking_settings
from app.models import (
    Appointment,
    AppointmentStatus,
    Employee,
    EmployeeService,
    EmployeeTimeOff,
    EmployeeWorkingHours,
    Service,
)


@dataclass(frozen=True)
class TimePreference:
    """Ograničenje po lokalnom vremenu POČETKA termina (granice uključene)."""

    not_before: time | None = None
    not_after: time | None = None

    def allows(self, local_start: time) -> bool:
        if self.not_before is not None and local_start < self.not_before:
            return False
        if self.not_after is not None and local_start > self.not_after:
            return False
        return True


@dataclass(frozen=True)
class Slot:
    employee_id: int
    start_at: datetime  # UTC, aware
    end_at: datetime  # kraj usluge (ovo se prikazuje mušteriji)
    blocked_until: datetime  # end_at + buffer (ovo blokira frizera)


def utc_now() -> datetime:
    return datetime.now(UTC)


def require_aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidInput(f"{name} mora imati vremensku zonu")
    return value.astimezone(UTC)


def _local_to_utc(day: date, at: time, tz: ZoneInfo, *, strict: bool) -> datetime | None:
    """Lokalno vreme salona u UTC.

    strict=True vraća None za vremena koja ne postoje (rupa pri prelasku na letnje
    računanje), jer se ona ne vraćaju istim lokalnim vremenom nakon konverzije.
    Duplo vreme (prelazak na zimsko) se tumači kao prvo pojavljivanje.
    """
    naive = datetime.combine(day, at)
    utc_value = naive.replace(tzinfo=tz).astimezone(UTC)
    if strict and utc_value.astimezone(tz).replace(tzinfo=None) != naive:
        return None
    return utc_value


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def find_available_slots(
    session: Session,
    service_id: int,
    employee_id: int | None,
    date_from: date,
    date_to: date,
    pref: TimePreference | None = None,
    limit: int | None = None,
    now: datetime | None = None,
    settings: BookingSettings | None = None,
) -> list[Slot]:
    """Slobodni početci termina za uslugu, rastuće po vremenu.

    Datumi su lokalni (u vremenskoj zoni salona), oba uključena. Sa `employee_id=None`
    vraća jedan slot po početnom vremenu; pri izjednačenju bira frizera sa najmanje
    termina tog dana. Buffer važi između termina istog frizera, ne mora da stane u
    radno vreme i ne važi prema odsustvu.
    """
    now = require_aware(now, "now") if now is not None else utc_now()
    settings = settings or load_booking_settings(session)
    tz = settings.tz
    if date_to < date_from:
        raise InvalidInput("date_to ne sme biti pre date_from")

    service = session.get(Service, service_id)
    if service is None or not service.active:
        raise NotFound("Usluga ne postoji ili nije aktivna")

    candidates = _candidate_employees(session, service_id, employee_id)
    if not candidates:
        return []
    candidate_ids = [e.id for e in candidates]

    window_start = _local_to_utc(date_from, time(0, 0), tz, strict=False)
    window_end = _local_to_utc(date_to + timedelta(days=1), time(0, 0), tz, strict=False)
    assert window_start is not None and window_end is not None

    hours = _load_working_hours(session, candidate_ids)
    time_off = _load_time_off(session, candidate_ids, window_start, window_end)
    busy = _load_busy_appointments(session, candidate_ids, window_start, window_end, now)

    day_counts: dict[tuple[int, date], int] = defaultdict(int)
    for appt in busy:
        day_counts[(appt.employee_id, appt.start_at.astimezone(tz).date())] += 1

    duration = timedelta(minutes=service.duration_minutes)
    earliest = now + settings.min_notice_delta
    latest = now + settings.max_advance_delta
    step = settings.slot_step

    found: list[Slot] = []
    day = date_from
    while day <= date_to:
        for emp_id in candidate_ids:
            for start_t, end_t in hours.get((emp_id, day.weekday()), []):
                interval_end = _local_to_utc(day, end_t, tz, strict=False)
                assert interval_end is not None
                minutes = start_t.hour * 60 + start_t.minute
                minutes = -(-minutes // step) * step  # prvi početak na mreži
                while minutes < end_t.hour * 60 + end_t.minute:
                    local_start = time(minutes // 60, minutes % 60)
                    minutes += step
                    start = _local_to_utc(day, local_start, tz, strict=True)
                    if start is None:
                        continue
                    end = start + duration
                    blocked_until = end + settings.buffer_delta
                    if end > interval_end or start < earliest or start > latest:
                        continue
                    if pref is not None and not pref.allows(local_start):
                        continue
                    if any(_overlaps(start, end, t0, t1) for t0, t1 in time_off.get(emp_id, [])):
                        continue
                    if any(
                        _overlaps(start, blocked_until, a.start_at, a.blocked_until)
                        for a in busy
                        if a.employee_id == emp_id
                    ):
                        continue
                    found.append(Slot(emp_id, start, end, blocked_until))
        day += timedelta(days=1)

    found.sort(key=lambda s: (s.start_at, s.employee_id))
    if employee_id is None:
        found = _one_slot_per_start(found, day_counts, tz)
    return found[:limit] if limit is not None else found


def _candidate_employees(
    session: Session, service_id: int, employee_id: int | None
) -> list[Employee]:
    query = (
        select(Employee)
        .join(EmployeeService, EmployeeService.employee_id == Employee.id)
        .where(EmployeeService.service_id == service_id, Employee.active.is_(True))
        .order_by(Employee.id)
    )
    if employee_id is not None:
        query = query.where(Employee.id == employee_id)
    employees = list(session.scalars(query))
    if employee_id is not None and not employees:
        raise InvalidInput("Taj frizer ne radi traženu uslugu ili nije aktivan")
    return employees


def _load_working_hours(
    session: Session, employee_ids: list[int]
) -> dict[tuple[int, int], list[tuple[time, time]]]:
    rows = session.execute(
        select(
            EmployeeWorkingHours.employee_id,
            EmployeeWorkingHours.weekday,
            EmployeeWorkingHours.start_time,
            EmployeeWorkingHours.end_time,
        )
        .where(EmployeeWorkingHours.employee_id.in_(employee_ids))
        .order_by(EmployeeWorkingHours.start_time)
    ).all()
    hours: dict[tuple[int, int], list[tuple[time, time]]] = defaultdict(list)
    for emp_id, weekday, start_t, end_t in rows:
        hours[(emp_id, weekday)].append((start_t, end_t))
    return hours


def _load_time_off(
    session: Session, employee_ids: list[int], lo: datetime, hi: datetime
) -> dict[int, list[tuple[datetime, datetime]]]:
    rows = session.execute(
        select(EmployeeTimeOff.employee_id, EmployeeTimeOff.start_at, EmployeeTimeOff.end_at).where(
            EmployeeTimeOff.employee_id.in_(employee_ids),
            EmployeeTimeOff.start_at < hi,
            EmployeeTimeOff.end_at > lo,
        )
    ).all()
    result: dict[int, list[tuple[datetime, datetime]]] = defaultdict(list)
    for emp_id, start_at, end_at in rows:
        result[emp_id].append((start_at, end_at))
    return result


def _load_busy_appointments(
    session: Session, employee_ids: list[int], lo: datetime, hi: datetime, now: datetime
) -> list[Appointment]:
    """Termini koji blokiraju frizera: potvrđeni i hold-ovi kojima rok nije istekao."""
    return list(
        session.scalars(
            select(Appointment).where(
                Appointment.employee_id.in_(employee_ids),
                Appointment.start_at < hi,
                Appointment.blocked_until > lo,
                or_(
                    Appointment.status == AppointmentStatus.confirmed,
                    (Appointment.status == AppointmentStatus.held)
                    & (Appointment.hold_expires_at > now),
                ),
            )
        )
    )


def _one_slot_per_start(
    slots: list[Slot], day_counts: dict[tuple[int, date], int], tz: ZoneInfo
) -> list[Slot]:
    """Za isto početno vreme zadrži frizera sa najmanje termina tog lokalnog dana."""
    best: dict[datetime, Slot] = {}
    for slot in slots:  # već sortirano po (start, employee_id)
        current = best.get(slot.start_at)
        local_day = slot.start_at.astimezone(tz).date()
        if current is None or day_counts[(slot.employee_id, local_day)] < day_counts[
            (current.employee_id, local_day)
        ]:
            best[slot.start_at] = slot
    return sorted(best.values(), key=lambda s: s.start_at)
