from datetime import UTC, date, datetime, time, timedelta

import pytest

from app.core.availability import TimePreference, find_available_slots
from app.core.errors import InvalidInput, NotFound
from app.models import AppointmentStatus
from tests.factories import (
    MONDAY,
    NOW,
    TZ,
    local,
    make_appointment,
    make_employee,
    make_service,
    make_time_off,
    set_setting,
)


def local_times(slots) -> list[str]:
    return [s.start_at.astimezone(TZ).strftime("%H:%M") for s in slots]


def monday_slots(db, service, employee=None, **kwargs):
    return find_available_slots(
        db, service.id, employee.id if employee else None, MONDAY, MONDAY, now=NOW, **kwargs
    )


def test_respects_working_hours_and_break(db):
    service = make_service(db, minutes=30)
    barber = make_employee(db, services=(service,))

    times = local_times(monday_slots(db, service, barber))

    assert times[0] == "09:00"
    assert "12:30" in times  # završava tačno u 13:00
    assert not {"12:45", "13:00", "13:15", "13:45"} & set(times)  # pauza
    assert "14:00" in times
    assert times[-1] == "16:30"
    assert len(times) == 15 + 11


def test_service_must_fit_before_break(db):
    service = make_service(db, minutes=50)
    barber = make_employee(db, services=(service,))

    times = local_times(monday_slots(db, service, barber))

    assert "12:00" in times  # 12:00-12:50
    assert "12:15" not in times  # 12:15-13:05 prelazi u pauzu


def test_no_slots_on_day_without_working_hours(db):
    service = make_service(db)
    barber = make_employee(db, services=(service,))
    saturday = MONDAY + timedelta(days=5)

    assert find_available_slots(db, service.id, barber.id, saturday, saturday, now=NOW) == []


def test_time_off_blocks_but_touching_is_allowed(db):
    service = make_service(db, minutes=30)
    barber = make_employee(db, services=(service,))
    make_time_off(db, barber, local(MONDAY, 10), local(MONDAY, 11))

    times = local_times(monday_slots(db, service, barber))

    assert "09:30" in times  # završava u 10:00, odsustvo počinje u 10:00
    assert "09:45" not in times
    assert "10:45" not in times
    assert "11:00" in times


def test_buffer_is_required_after_and_before_an_appointment(db):
    service = make_service(db, minutes=30)
    barber = make_employee(db, services=(service,))
    make_appointment(db, barber, service, local(MONDAY, 10))  # 10:00-10:30, buffer do 10:40

    times = local_times(monday_slots(db, service, barber))

    assert "09:15" in times  # 09:15-09:45 (+buffer 09:55) ne dira termin u 10:00
    assert "09:30" not in times  # buffer ovog termina (do 10:10) zalazi u termin u 10:00
    assert not {"10:00", "10:15", "10:30"} & set(times)
    assert "10:45" in times  # prvi početak posle buffer-a (10:40) na mreži od 15 min


def test_min_notice(db):
    service = make_service(db)
    barber = make_employee(db, services=(service,))
    now = local(MONDAY, 8, 30)  # min_notice je 60 min

    slots = find_available_slots(db, service.id, barber.id, MONDAY, MONDAY, now=now)

    assert local_times(slots)[0] == "09:30"


def test_max_advance(db):
    service = make_service(db)
    barber = make_employee(db, services=(service,))
    day = date(2027, 1, 5)  # NOW + 30 dana je 2027-01-05 09:00 po lokalnom vremenu
    assert day.weekday() == 1

    slots = find_available_slots(db, service.id, barber.id, day, day, now=NOW)

    assert local_times(slots) == ["09:00"]


def test_dst_spring_forward_skips_nonexistent_local_times(db):
    sunday = date(2027, 3, 28)  # 02:00 -> 03:00
    assert sunday.weekday() == 6
    service = make_service(db, minutes=30)
    barber = make_employee(db, services=(service,), hours={6: [(time(0, 0), time(6, 0))]})
    set_setting(db, "max_advance", 400)
    now = datetime(2027, 3, 1, tzinfo=UTC)

    slots = find_available_slots(db, service.id, barber.id, sunday, sunday, now=now)

    times = local_times(slots)
    assert not [t for t in times if t.startswith("02:")]
    assert "01:45" in times and "03:00" in times
    assert len(times) == 19  # 5 sati realnog vremena umesto 6
    gap = slots[times.index("03:00")].start_at - slots[times.index("01:45")].start_at
    assert gap == timedelta(minutes=15)


def test_dst_fall_back_has_no_duplicate_local_times(db):
    sunday = date(2026, 10, 25)  # 03:00 -> 02:00, lokalno 02:xx se javlja dvaput
    assert sunday.weekday() == 6
    service = make_service(db, minutes=30)
    barber = make_employee(db, services=(service,), hours={6: [(time(0, 0), time(6, 0))]})
    now = datetime(2026, 10, 1, tzinfo=UTC)

    slots = find_available_slots(db, service.id, barber.id, sunday, sunday, now=now)

    times = local_times(slots)
    assert len(times) == len(set(times)) == 23
    starts = [s.start_at for s in slots]
    assert starts == sorted(starts)


def test_any_barber_returns_one_slot_per_start_and_prefers_less_busy(db):
    service = make_service(db, minutes=30)
    a = make_employee(db, "Ana", services=(service,))
    b = make_employee(db, "Boris", services=(service,))
    make_appointment(db, b, service, local(MONDAY, 15))

    slots = monday_slots(db, service)

    assert len({s.start_at for s in slots}) == len(slots)
    by_time = {t: s.employee_id for t, s in zip(local_times(slots), slots)}
    assert by_time["10:00"] == a.id  # Ana ima 0 termina, Boris 1
    assert by_time["15:00"] == a.id  # Boris je zauzet

    make_appointment(db, a, service, local(MONDAY, 16))
    make_appointment(db, a, service, local(MONDAY, 9))
    slots = monday_slots(db, service)
    by_time = {t: s.employee_id for t, s in zip(local_times(slots), slots)}
    assert by_time["11:00"] == b.id  # Ana ima 2 termina, Boris 1


def test_specific_barber_only_returns_that_barber(db):
    service = make_service(db)
    make_employee(db, "Ana", services=(service,))
    b = make_employee(db, "Boris", services=(service,))

    slots = monday_slots(db, service, b)

    assert {s.employee_id for s in slots} == {b.id}


def test_time_preference_filters_by_start_time(db):
    service = make_service(db)
    barber = make_employee(db, services=(service,))

    slots = monday_slots(
        db, service, barber, pref=TimePreference(not_before=time(15, 0), not_after=time(16, 0))
    )

    assert local_times(slots) == ["15:00", "15:15", "15:30", "15:45", "16:00"]


def test_limit(db):
    service = make_service(db)
    make_employee(db, services=(service,))

    assert len(monday_slots(db, service, limit=3)) == 3


def test_held_blocks_until_it_expires(db):
    service = make_service(db, minutes=30)
    barber = make_employee(db, services=(service,))
    start = local(MONDAY, 10)
    make_appointment(
        db, barber, service, start, AppointmentStatus.held, hold_expires_at=NOW + timedelta(minutes=5)
    )

    active = local_times(monday_slots(db, service, barber))
    later = local_times(
        find_available_slots(
            db, service.id, barber.id, MONDAY, MONDAY, now=NOW + timedelta(minutes=6)
        )
    )

    assert "10:00" not in active
    assert "10:00" in later


def test_cancelled_appointment_does_not_block(db):
    service = make_service(db)
    barber = make_employee(db, services=(service,))
    make_appointment(db, barber, service, local(MONDAY, 10), AppointmentStatus.cancelled)

    assert "10:00" in local_times(monday_slots(db, service, barber))


def test_inactive_and_unrelated_employees_are_excluded(db):
    service = make_service(db)
    other = make_service(db, name="Beard Trim")
    active = make_employee(db, "Ana", services=(service,))
    make_employee(db, "Boris", services=(service,), active=False)
    unrelated = make_employee(db, "Cane", services=(other,))

    slots = monday_slots(db, service)

    assert {s.employee_id for s in slots} == {active.id}
    with pytest.raises(InvalidInput):
        monday_slots(db, service, unrelated)


def test_inactive_or_missing_service(db):
    service = make_service(db, active=False)
    make_employee(db, services=(service,))

    with pytest.raises(NotFound):
        monday_slots(db, service)
    with pytest.raises(NotFound):
        find_available_slots(db, 9999, None, MONDAY, MONDAY, now=NOW)


def test_rejects_naive_now_and_reversed_range(db):
    service = make_service(db)
    make_employee(db, services=(service,))

    with pytest.raises(InvalidInput):
        find_available_slots(db, service.id, None, MONDAY, MONDAY, now=datetime(2026, 12, 6, 8))
    with pytest.raises(InvalidInput):
        find_available_slots(db, service.id, None, MONDAY, MONDAY - timedelta(days=1), now=NOW)
