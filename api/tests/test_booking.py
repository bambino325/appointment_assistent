import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.availability import find_available_slots
from app.core.booking import (
    authorize_by_token,
    cancel_booking,
    confirm_booking,
    hold_slot,
    reschedule_booking,
)
from app.core.errors import (
    HoldExpired,
    InvalidInput,
    InvalidState,
    NotAuthorized,
    SlotUnavailable,
    TooLateToChange,
)
from app.models import Appointment, AppointmentStatus, NotifyVia
from tests.factories import (
    MONDAY,
    NOW,
    local,
    make_appointment,
    make_employee,
    make_service,
)


@pytest.fixture
def world(db):
    service = make_service(db, minutes=30)
    barber = make_employee(db, "Ana", services=(service,))
    return service, barber


def book(db, service, barber, hour, minute=0, name="Pera Perić", email="pera@test.local"):
    hold = hold_slot(db, service.id, barber.id, local(MONDAY, hour, minute), now=NOW)
    return confirm_booking(db, hold.id, name, email=email, now=NOW)


def status_in_db(db, appointment_id):
    return db.scalar(select(Appointment.status).where(Appointment.id == appointment_id))


# --- hold + confirm ---


def test_hold_then_confirm(db, world):
    service, barber = world
    hold = hold_slot(db, service.id, barber.id, local(MONDAY, 10), now=NOW)

    assert hold.status == AppointmentStatus.held
    assert hold.hold_expires_at == NOW + timedelta(minutes=5)
    assert hold.end_at == local(MONDAY, 10, 30)
    assert hold.blocked_until == local(MONDAY, 10, 40)

    result = confirm_booking(
        db, hold.id, "  Pera Perić ", email="pera@test.local", phone="064 123-4567", now=NOW
    )
    appt = result.appointment

    assert appt.status == AppointmentStatus.confirmed
    assert appt.hold_expires_at is None
    assert re.fullmatch(r"TC-[A-HJ-NP-Z2-9]{6}", appt.booking_reference)
    assert appt.customer_name == "Pera Perić"
    assert appt.customer_phone == "+381641234567"
    assert appt.notify_via == NotifyVia.email
    assert appt.management_token_hash and appt.management_token_hash != result.management_token
    assert authorize_by_token(db, appt.booking_reference, result.management_token) is appt


def test_confirm_requires_name_and_valid_contact(db, world):
    service, barber = world
    hold = hold_slot(db, service.id, barber.id, local(MONDAY, 10), now=NOW)

    with pytest.raises(InvalidInput):
        confirm_booking(db, hold.id, "Pera", now=NOW)  # nema kontakta
    with pytest.raises(InvalidInput):
        confirm_booking(db, hold.id, "Pera", email="nije-mejl", now=NOW)
    with pytest.raises(InvalidInput):
        confirm_booking(db, hold.id, "Pera", phone="12", now=NOW)
    with pytest.raises(InvalidInput):
        confirm_booking(db, hold.id, "  ", email="pera@test.local", now=NOW)
    assert status_in_db(db, hold.id) == AppointmentStatus.held


def test_phone_only_booking_uses_sms(db, world):
    service, barber = world
    hold = hold_slot(db, service.id, barber.id, local(MONDAY, 10), now=NOW)

    result = confirm_booking(db, hold.id, "Pera", phone="+38164 1234567", now=NOW)

    assert result.appointment.notify_via == NotifyVia.sms


def test_confirm_expired_unknown_or_repeated(db, world):
    service, barber = world
    hold = hold_slot(db, service.id, barber.id, local(MONDAY, 10), now=NOW)

    with pytest.raises(HoldExpired):
        confirm_booking(db, hold.id, "Pera", email="p@test.local", now=NOW + timedelta(minutes=6))
    with pytest.raises(HoldExpired):
        confirm_booking(db, 99999, "Pera", email="p@test.local", now=NOW)

    confirm_booking(db, hold.id, "Pera", email="p@test.local", now=NOW)
    with pytest.raises(InvalidState):
        confirm_booking(db, hold.id, "Pera", email="p@test.local", now=NOW)


def test_hold_rejects_taken_overlapping_offgrid_and_too_soon_slots(db, world):
    service, barber = world
    book(db, service, barber, 10)  # 10:00-10:30, buffer do 10:40

    for hour, minute in [(10, 0), (10, 15), (10, 30), (9, 30), (10, 10), (3, 0)]:
        with pytest.raises(SlotUnavailable):
            hold_slot(db, service.id, barber.id, local(MONDAY, hour, minute), now=NOW)
    with pytest.raises(SlotUnavailable):  # min_notice 60 min
        hold_slot(
            db, service.id, barber.id, local(MONDAY, 11), now=local(MONDAY, 10, 30)
        )

    hold_slot(db, service.id, barber.id, local(MONDAY, 10, 45), now=NOW)  # prvi posle buffer-a


def test_expired_hold_does_not_block_and_is_removed(db, world):
    service, barber = world
    start = local(MONDAY, 10)
    first = hold_slot(db, service.id, barber.id, start, now=NOW)
    first_id = first.id

    second = hold_slot(db, service.id, barber.id, start, now=NOW + timedelta(minutes=6))

    assert second.id != first_id
    assert db.scalar(select(func.count()).select_from(Appointment)) == 1


# --- EXCLUDE constraint ---


def test_database_rejects_overlapping_active_appointments(db, world):
    service, barber = world
    make_appointment(db, barber, service, local(MONDAY, 10))

    with pytest.raises(IntegrityError) as excinfo:
        make_appointment(db, barber, service, local(MONDAY, 10, 20), reference="TC-OTHER1")
    assert excinfo.value.orig.sqlstate == "23P01"
    db.rollback()


def test_database_allows_overlap_for_cancelled_or_other_barber(db, world):
    service, barber = world
    other = make_employee(db, "Boris", services=(service,))
    make_appointment(db, barber, service, local(MONDAY, 10))

    make_appointment(
        db, barber, service, local(MONDAY, 10), AppointmentStatus.cancelled, reference="TC-CANC01"
    )
    make_appointment(db, other, service, local(MONDAY, 10), reference="TC-OTHR01")


@pytest.mark.parametrize("hour", [9, 10, 11, 12, 14])
def test_concurrent_holds_for_same_slot_only_one_wins(session_factory, db, world, hour):
    service, barber = world
    db.commit()
    start = local(MONDAY, hour)
    barrier = Barrier(2)

    def attempt(_):
        with session_factory() as session:
            barrier.wait(timeout=10)
            try:
                hold_slot(session, service.id, barber.id, start, now=NOW)
                session.commit()
                return "ok"
            except SlotUnavailable:
                session.rollback()
                return "unavailable"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(attempt, range(2)))

    assert results == ["ok", "unavailable"]
    assert db.scalar(select(func.count()).select_from(Appointment)) == 1


# --- autorizacija ---


def test_authorize_by_token(db, world):
    service, barber = world
    result = book(db, service, barber, 10)
    reference = result.appointment.booking_reference

    assert authorize_by_token(db, reference.lower(), result.management_token)
    with pytest.raises(NotAuthorized):
        authorize_by_token(db, reference, "pogresan-token")
    with pytest.raises(NotAuthorized):
        authorize_by_token(db, "TC-NEMA00", result.management_token)
    with pytest.raises(NotAuthorized):
        authorize_by_token(db, reference, "")


# --- otkazivanje ---


def test_cancel_frees_slot(db, world):
    service, barber = world
    appt = book(db, service, barber, 10).appointment

    cancel_booking(db, appt, now=NOW)

    assert status_in_db(db, appt.id) == AppointmentStatus.cancelled
    slots = find_available_slots(db, service.id, barber.id, MONDAY, MONDAY, now=NOW)
    assert local(MONDAY, 10) in [s.start_at for s in slots]


def test_cancel_cutoff_boundary(db, world):
    service, barber = world
    appt = book(db, service, barber, 10).appointment  # cutoff 2h -> 08:00 lokalno

    with pytest.raises(TooLateToChange):
        cancel_booking(db, appt, now=local(MONDAY, 8, 1))
    assert status_in_db(db, appt.id) == AppointmentStatus.confirmed

    cancel_booking(db, appt, now=local(MONDAY, 8, 0))  # tačno na granici je dozvoljeno
    assert status_in_db(db, appt.id) == AppointmentStatus.cancelled


def test_staff_can_cancel_after_cutoff(db, world):
    service, barber = world
    appt = book(db, service, barber, 10).appointment

    cancel_booking(db, appt, now=local(MONDAY, 9, 50), enforce_cutoff=False)

    assert status_in_db(db, appt.id) == AppointmentStatus.cancelled


def test_cancel_twice_or_unconfirmed_fails(db, world):
    service, barber = world
    appt = book(db, service, barber, 10).appointment
    cancel_booking(db, appt, now=NOW)
    hold = hold_slot(db, service.id, barber.id, local(MONDAY, 11), now=NOW)

    with pytest.raises(InvalidState):
        cancel_booking(db, appt, now=NOW)
    with pytest.raises(InvalidState):
        cancel_booking(db, hold, now=NOW)


# --- pomeranje ---


def test_reschedule_creates_new_and_cancels_old(db, world):
    service, barber = world
    old_result = book(db, service, barber, 10)
    old = old_result.appointment

    result = reschedule_booking(db, old, local(MONDAY, 15), now=NOW)
    new = result.appointment

    assert status_in_db(db, old.id) == AppointmentStatus.cancelled
    assert new.status == AppointmentStatus.confirmed
    assert new.rescheduled_from_id == old.id
    assert new.start_at == local(MONDAY, 15)
    assert new.booking_reference != old.booking_reference
    assert new.customer_name == old.customer_name and new.customer_email == old.customer_email
    assert authorize_by_token(db, new.booking_reference, result.management_token) is new


def test_reschedule_can_overlap_own_old_slot(db, world):
    service, barber = world
    old = book(db, service, barber, 10).appointment

    new = reschedule_booking(db, old, local(MONDAY, 10, 15), now=NOW).appointment

    assert new.start_at == local(MONDAY, 10, 15)
    assert status_in_db(db, old.id) == AppointmentStatus.cancelled


def test_reschedule_to_taken_slot_leaves_old_untouched(db, world):
    service, barber = world
    old = book(db, service, barber, 10, name="Prvi").appointment
    book(db, service, barber, 15, name="Drugi")

    with pytest.raises(SlotUnavailable):
        reschedule_booking(db, old, local(MONDAY, 15), now=NOW)

    assert status_in_db(db, old.id) == AppointmentStatus.confirmed
    assert old.status == AppointmentStatus.confirmed
    assert db.scalar(select(func.count()).select_from(Appointment)) == 2


def test_reschedule_after_cutoff_fails(db, world):
    service, barber = world
    old = book(db, service, barber, 10).appointment

    with pytest.raises(TooLateToChange):
        reschedule_booking(db, old, local(MONDAY, 15), now=local(MONDAY, 9))

    assert status_in_db(db, old.id) == AppointmentStatus.confirmed


def test_reschedule_to_other_barber(db, world):
    service, barber = world
    other = make_employee(db, "Boris", services=(service,))
    old = book(db, service, barber, 10).appointment

    new = reschedule_booking(db, old, local(MONDAY, 10), new_employee_id=other.id, now=NOW).appointment

    assert new.employee_id == other.id
