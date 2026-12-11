"""Worker: podsetnici, lista čekanja i istek hold-ova."""

import smtplib
from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.availability import TimePreference, find_available_slots
from app.core.booking import (
    appointment_by_token,
    appointment_hold_by_token,
    cancel_booking,
    confirm_booking,
    expire_holds,
    hold_slot,
)
from app.core.errors import HoldExpired, InvalidInput, InvalidState, NotAuthorized
from app.core.reminders import queue_due_reminders
from app.core.waitlist import accept_offer, expire_past_entries, join_waitlist, offer_free_slots
from app.db import get_db, get_session_factory
from app.main import app
from app.models import (
    Appointment,
    AppointmentStatus,
    Notification,
    NotificationStatus,
    WaitlistStatus,
)
from app.notifications import send_pending
from app.routers.public import get_now
from app.worker.jobs import run_once
from tests.factories import MONDAY, local, make_appointment, make_employee, make_service
from tests.test_notifications import FakeSMTP

NOON = local(date(2026, 12, 6), 12)  # nedelja u podne: unutar sati za ponude
TUESDAY = MONDAY + timedelta(days=1)
LONG_AGO = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.fail = [], False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)


@pytest.fixture
def salon(db):
    service = make_service(db)
    # Jedan frizer, ponedeljkom tačno jedan slot (09:00).
    barber = make_employee(db, services=(service,), hours={0: [(time(9, 0), time(9, 30))]})
    db.commit()
    return service, barber


def booked(db, salon, start, created_at=LONG_AGO):
    service, barber = salon
    appt = make_appointment(db, barber, service, start)
    appt.created_at = created_at
    db.commit()
    return appt


def wait(db, salon, name="Pera", email="pera@test.local", **kwargs):
    entry = join_waitlist(db, salon[0].id, MONDAY, MONDAY, name, email=email, **kwargs)
    db.commit()
    return entry


def templates(db):
    return list(db.scalars(select(Notification.template).order_by(Notification.id)))


def offer_token(db, recipient="pera@test.local"):
    item = db.scalar(
        select(Notification)
        .where(Notification.template == "waitlist_offer", Notification.recipient == recipient)
        .order_by(Notification.id.desc())
    )
    return item.payload["offer_url"].rsplit("/", 1)[1]


# --- podsetnici ---


def test_each_reminder_is_queued_once_in_its_window(db, salon):
    appt = booked(db, salon, local(MONDAY, 9))
    start = appt.start_at

    assert queue_due_reminders(db, start - timedelta(hours=25)) == 0
    assert queue_due_reminders(db, start - timedelta(hours=23)) == 1
    assert queue_due_reminders(db, start - timedelta(hours=22)) == 0
    assert queue_due_reminders(db, start - timedelta(minutes=119)) == 1
    assert queue_due_reminders(db, start - timedelta(minutes=60)) == 0
    assert queue_due_reminders(db, start + timedelta(minutes=1)) == 0
    assert templates(db) == ["reminder_early", "reminder_late"]


def test_booking_made_inside_window_skips_that_reminder(db, salon):
    start = local(MONDAY, 9)
    booked(db, salon, start, created_at=start - timedelta(hours=5))

    assert queue_due_reminders(db, start - timedelta(hours=4)) == 0
    assert queue_due_reminders(db, start - timedelta(hours=2)) == 1
    assert templates(db) == ["reminder_late"]


def test_after_downtime_only_the_late_reminder_is_sent(db, salon):
    appt = booked(db, salon, local(MONDAY, 9))

    assert queue_due_reminders(db, appt.start_at - timedelta(hours=1)) == 1
    assert templates(db) == ["reminder_late"]


def test_reminder_text_and_no_reminder_for_cancelled(db, salon):
    appt = booked(db, salon, local(MONDAY, 9))
    now = appt.start_at - timedelta(hours=20)
    queue_due_reminders(db, now)
    assert send_pending(db, now=now) == 1
    body = FakeSMTP.sent[0].get_content()
    assert appt.booking_reference in body and "120 minuta" in body

    # Otkazan posle stavljanja u outbox: drugi podsetnik se ne šalje.
    later = appt.start_at - timedelta(hours=2)
    queue_due_reminders(db, later)
    appt.status = AppointmentStatus.cancelled
    db.flush()
    assert send_pending(db, now=later) == 0
    last = db.scalar(select(Notification).order_by(Notification.id.desc()))
    assert last.status == NotificationStatus.failed


# --- lista čekanja ---


def test_free_slot_is_offered_in_order_and_held(db, salon):
    first = wait(db, salon)
    second = wait(db, salon, name="Mika", email="mika@test.local")

    assert offer_free_slots(db, NOON) == [first]
    db.commit()

    hold = db.get(Appointment, first.offered_appointment_id)
    assert first.status == WaitlistStatus.offered
    assert hold.status == AppointmentStatus.held and hold.start_at == local(MONDAY, 9)
    assert hold.hold_expires_at == NOON + timedelta(minutes=20)
    assert second.status == WaitlistStatus.waiting
    assert find_available_slots(db, salon[0].id, None, MONDAY, MONDAY, now=NOON) == []
    assert offer_free_slots(db, NOON + timedelta(minutes=1)) == []


def test_unanswered_offer_leaves_list_and_goes_to_next(db, salon):
    first = wait(db, salon)
    second = wait(db, salon, name="Mika", email="mika@test.local")
    offer_free_slots(db, NOON)
    token = offer_token(db)
    db.commit()
    later = NOON + timedelta(minutes=21)

    assert offer_free_slots(db, later) == [second]
    db.commit()
    db.refresh(first)

    assert first.status == WaitlistStatus.expired and first.offered_appointment_id is None
    with pytest.raises(NotAuthorized):
        accept_offer(db, token, later)


def test_regular_booking_still_works_over_an_expired_offer(db, salon):
    """Hold ponude ima strani ključ sa liste; brisanje isteklog ne sme da pukne."""
    entry = wait(db, salon)
    offer_free_slots(db, NOON)
    db.commit()

    hold_slot(db, salon[0].id, salon[1].id, local(MONDAY, 9), now=NOON + timedelta(minutes=30))
    db.commit()
    db.refresh(entry)

    assert entry.status == WaitlistStatus.expired


def test_offered_hold_can_be_confirmed_only_with_its_token(db, salon):
    entry = wait(db, salon)
    offer_free_slots(db, NOON)
    hold_id = entry.offered_appointment_id
    token = offer_token(db)

    with pytest.raises(HoldExpired):
        confirm_booking(db, hold_id, "Uljez", email="u@test.local", now=NOON)
    with pytest.raises(HoldExpired):
        confirm_booking(db, hold_id, "Uljez", email="u@test.local", now=NOON, offer_token="x")
    with pytest.raises(NotAuthorized):
        appointment_by_token(db, token)  # ponuda još nije rezervacija

    result = accept_offer(db, token, NOON)

    assert result.appointment.status == AppointmentStatus.confirmed
    assert result.appointment.customer_email == "pera@test.local"
    assert entry.status == WaitlistStatus.accepted
    assert appointment_by_token(db, result.management_token).id == hold_id
    with pytest.raises(NotAuthorized):
        accept_offer(db, token, NOON)
    # Prihvaćen termin preživljava čišćenje hold-ova.
    assert expire_holds(db, NOON + timedelta(days=1)) == 0


def test_cancellation_frees_slot_for_the_waiting_customer(db, salon):
    appt = booked(db, salon, local(MONDAY, 9))
    entry = wait(db, salon)
    assert offer_free_slots(db, NOON) == []

    cancel_booking(db, appt, now=NOON)

    assert offer_free_slots(db, NOON) == [entry]


@pytest.mark.parametrize(("hour", "minute", "sends"), [(7, 59, False), (8, 0, True), (20, 59, True), (21, 0, False)])
def test_offers_only_during_daytime(db, salon, hour, minute, sends):
    wait(db, salon)

    offered = offer_free_slots(db, local(date(2026, 12, 6), hour, minute))

    assert bool(offered) is sends


def test_waitlist_requires_email(db, salon):
    with pytest.raises(InvalidInput):
        join_waitlist(db, salon[0].id, MONDAY, MONDAY, "Pera")
    with pytest.raises(InvalidInput):
        join_waitlist(db, salon[0].id, MONDAY, MONDAY, "Pera", email="nije-mejl")


def test_offer_respects_time_preference(db, salon):
    wait(db, salon, name="Mika", email="mika@test.local", pref=TimePreference(time(12, 0), None))
    zika = wait(db, salon, name="Žika", email="zika@test.local")

    assert offer_free_slots(db, NOON) == [zika]


def test_past_entries_expire(db, salon):
    entry = wait(db, salon)

    assert expire_past_entries(db, local(MONDAY, 23)) == 0
    assert expire_past_entries(db, local(TUESDAY, 0, 1)) == 1
    db.refresh(entry)
    assert entry.status == WaitlistStatus.expired


def test_run_once_sends_offer_and_scrubs_link(db, session_factory, salon):
    wait(db, salon)

    counts = run_once(session_factory, now=NOON)

    assert counts["offers"] == 1 and counts["sent"] == 1
    assert "/waitlist/" in FakeSMTP.sent[0].get_content()
    item = db.scalar(select(Notification))
    assert item.status == NotificationStatus.sent and "offer_url" not in item.payload


def test_offer_routes_show_and_accept(db, session_factory, salon):
    wait(db, salon)
    offer_free_slots(db, NOON)
    token = offer_token(db)
    db.commit()

    def override_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.dependency_overrides[get_now] = lambda: NOON
    try:
        client = TestClient(app)
        offer = client.get(f"/waitlist/{token}")
        assert offer.status_code == 200
        assert offer.json()["status"] == "held" and offer.json()["customer_name"] == "Pera"
        assert client.get(f"/manage/{token}").status_code == 404

        accepted = client.post(f"/waitlist/{token}/accept")
        assert accepted.status_code == 200 and accepted.json()["status"] == "confirmed"
        assert "/booking/" in accepted.json()["manage_url"]
        assert client.post(f"/waitlist/{token}/accept").status_code == 404
    finally:
        app.dependency_overrides.clear()


# --- konkurentnost ---


def test_second_worker_skips_locked_entries_and_appointments(db, session_factory, salon):
    wait(db, salon)
    booked(db, salon, NOON + timedelta(hours=20))  # ponedeljak 08:00, ne zauzima slot u 09:00
    now = NOON

    with session_factory() as first, session_factory() as second:
        assert len(offer_free_slots(first, now)) == 1
        assert queue_due_reminders(first, now) == 1
        # Prvi još nije komitovao.
        assert offer_free_slots(second, now) == []
        assert queue_due_reminders(second, now) == 0
        first.commit()
        second.rollback()
        assert queue_due_reminders(second, now) == 0


def test_offer_accepted_meanwhile_cannot_be_confirmed_again(db, session_factory, salon):
    wait(db, salon)
    offer_free_slots(db, NOON)
    token = offer_token(db)
    db.commit()

    with session_factory() as slow:
        hold = appointment_hold_by_token(slow, token)  # učitan pre nego što drugi potvrdi
        accept_offer(db, token, NOON)
        db.commit()

        with pytest.raises(InvalidState):
            confirm_booking(
                slow, hold.id, "Pera", email="pera@test.local", now=NOON, offer_token=token
            )
