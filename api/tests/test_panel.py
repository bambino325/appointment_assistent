"""Panel: prijava, pristup po ulogama, raspored, no-show, otkazivanje, radno vreme, mejlovi."""

import smtplib
from datetime import time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.admin.auth import create_token, hash_password
from app.admin.routes import get_login_limiter
from app.channels.ratelimit import RateLimiter
from app.core import staff
from app.core.availability import find_available_slots, utc_now
from app.core.booking import cancel_booking, confirm_booking, hold_slot, reschedule_booking
from app.core.errors import InvalidInput, InvalidState, NotFound, SlotUnavailable
from app.db import get_db, get_session_factory
from app.main import app
from app.models import (
    Appointment,
    AppointmentStatus,
    Employee,
    Notification,
    Role,
)
from app.notifications import render
from app.routers.public import get_now
from tests.factories import MONDAY, NOW, local, make_appointment, make_employee, make_service

PASSWORD = "tajna-lozinka-1"
PASSWORD_HASH = hash_password(PASSWORD)  # bcrypt je namerno spor, pa jednom za sve testove


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send_message(self, message):
        FakeSMTP.sent.append(message)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)


class World:
    def __init__(self, db):
        self.service = make_service(db)
        self.ana = make_employee(db, "Ana", services=(self.service,))
        self.boris = make_employee(db, "Boris", services=(self.service,))
        self.admin = Employee(
            first_name="Vlasnik", last_name="Test", email="owner@test.local", role=Role.admin
        )
        db.add(self.admin)
        for employee in (self.ana, self.boris, self.admin):
            employee.password_hash = PASSWORD_HASH
        db.commit()


@pytest.fixture
def world(db):
    return World(db)


@pytest.fixture
def clock():
    return {"now": NOW}


@pytest.fixture
def client(session_factory, clock):
    def override_db():
        with session_factory() as session:
            yield session

    limiter = RateLimiter(100)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.dependency_overrides[get_now] = lambda: clock["now"]
    app.dependency_overrides[get_login_limiter] = lambda: limiter
    yield TestClient(app)
    app.dependency_overrides.clear()


def auth(employee) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(employee)}"}


def book(db, world, barber=None, start=None, email="pera@test.local", phone=None) -> Appointment:
    barber = barber or world.ana
    hold = hold_slot(db, world.service.id, barber.id, start or local(MONDAY, 10), now=NOW)
    appt = confirm_booking(db, hold.id, "Pera", email, phone, now=NOW).appointment
    db.commit()
    return appt


def notifications(db) -> list[Notification]:
    return list(db.scalars(select(Notification).order_by(Notification.id)))


# ---------- prijava ----------


def test_login_returns_token_that_works(client, world):
    response = client.post("/panel/login", json={"email": " Ana@Test.local ", "password": PASSWORD})

    assert response.status_code == 200
    assert response.json()["user"] == {"id": world.ana.id, "first_name": "Ana", "role": "barber"}
    token = response.json()["token"]
    me = client.get("/panel/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["id"] == world.ana.id


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("ana@test.local", "pogresna-lozinka"),
        ("niko@test.local", PASSWORD),
        ("ana@test.local", "x" * 100),
    ],
)
def test_login_rejects_bad_credentials_with_the_same_answer(client, world, email, password):
    response = client.post("/panel/login", json={"email": email, "password": password})

    assert response.status_code == 401
    assert response.json()["detail"] == "Pogrešan email ili lozinka."


def test_login_rejects_inactive_and_passwordless_accounts(client, db, world):
    world.ana.active = False
    world.boris.password_hash = None
    db.commit()

    for email in ("ana@test.local", "boris@test.local"):
        response = client.post("/panel/login", json={"email": email, "password": PASSWORD})
        assert response.status_code == 401


def test_login_is_rate_limited(client, world):
    limiter = RateLimiter(3)
    app.dependency_overrides[get_login_limiter] = lambda: limiter
    body = {"email": "ana@test.local", "password": "pogresna-lozinka"}

    codes = [client.post("/panel/login", json=body).status_code for _ in range(4)]

    assert codes == [401, 401, 401, 429]


def test_token_stops_working_when_expired_deactivated_or_password_changed(client, db, world):
    expired = create_token(world.ana, now=utc_now() - timedelta(hours=9))
    good = auth(world.ana)
    for headers in ({}, {"Authorization": f"Bearer {expired}"}, {"Authorization": "Bearer nije"}):
        assert client.get("/panel/me", headers=headers).status_code == 401
    assert client.get("/panel/me", headers=good).status_code == 200

    world.ana.password_hash = hash_password("nova-lozinka-22")
    db.commit()
    assert client.get("/panel/me", headers=good).status_code == 401

    fresh = auth(world.ana)
    world.ana.active = False
    db.commit()
    assert client.get("/panel/me", headers=fresh).status_code == 401


def test_password_length_is_validated():
    with pytest.raises(InvalidInput):
        hash_password("kratka")
    with pytest.raises(InvalidInput):
        hash_password("š" * 40)  # 80 bajtova


# ---------- pristup po ulogama ----------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/panel/services"),
        ("post", "/panel/services"),
        ("get", "/panel/employees"),
        ("patch", "/panel/employees/1"),
        ("put", "/panel/employees/1/working-hours"),
        ("post", "/panel/employees/1/time-off"),
        ("delete", "/panel/time-off/1"),
        ("post", "/panel/appointments/1/cancel"),
        ("post", "/panel/appointments/1/no-show"),
    ],
)
def test_barber_cannot_use_admin_routes(client, world, method, path):
    assert client.request(method, path, headers=auth(world.ana), json={}).status_code == 403
    assert client.request(method, path, json={}).status_code == 401


def test_barber_sees_only_own_schedule(client, db, world):
    mine = book(db, world, world.ana)
    book(db, world, world.boris, email="drugi@test.local")

    response = client.get(f"/panel/schedule?day={MONDAY}", headers=auth(world.ana))

    assert response.status_code == 200
    data = response.json()
    assert [b["id"] for b in data["barbers"]] == [world.ana.id]
    assert [a["id"] for a in data["appointments"]] == [mine.id]
    assert data["appointments"][0]["can_cancel"] is False
    other = client.get(f"/panel/schedule?barber_id={world.boris.id}", headers=auth(world.ana))
    assert other.status_code == 403


def test_admin_week_view_covers_monday_to_sunday_without_cancelled_or_held(client, db, world):
    kept = book(db, world, world.ana)
    cancelled = book(db, world, world.boris, email="drugi@test.local")
    cancel_booking(db, cancelled, now=NOW)
    hold_slot(db, world.service.id, world.ana.id, local(MONDAY, 11), now=NOW)
    make_appointment(db, world.ana, world.service, local(MONDAY + timedelta(days=7), 10))
    db.commit()

    thursday = MONDAY + timedelta(days=3)
    data = client.get(
        f"/panel/schedule?view=week&day={thursday}", headers=auth(world.admin)
    ).json()

    assert data["date_from"] == MONDAY.isoformat()
    assert data["date_to"] == (MONDAY + timedelta(days=6)).isoformat()
    assert [a["id"] for a in data["appointments"]] == [kept.id]
    assert len(data["barbers"]) == 2 and data["working_hours"]


# ---------- otkazivanje, no-show i mejlovi ----------


def test_admin_cancel_ignores_cutoff_and_notifies_customer_and_barber(client, db, world, clock):
    appt = book(db, world)
    clock["now"] = appt.start_at - timedelta(minutes=5)

    response = client.post(f"/panel/appointments/{appt.id}/cancel", headers=auth(world.admin))

    assert response.status_code == 200
    assert response.json()["customer_notified"] is True
    assert response.json()["appointment"]["status"] == "cancelled"
    assert sorted(m["To"] for m in FakeSMTP.sent) == ["ana@test.local", "pera@test.local"]


def test_admin_cancel_of_phone_only_customer_says_nobody_was_emailed(client, db, world):
    appt = book(db, world, email=None, phone="0641234567")

    response = client.post(f"/panel/appointments/{appt.id}/cancel", headers=auth(world.admin))

    assert response.json()["customer_notified"] is False
    assert response.json()["appointment"]["customer_phone"] == "+381641234567"
    assert [m["To"] for m in FakeSMTP.sent] == ["ana@test.local"]
    assert "+381641234567" in FakeSMTP.sent[0].get_content()


def test_cannot_cancel_finished_appointment(db, world):
    appt = book(db, world)

    with pytest.raises(InvalidState):
        staff.cancel_by_staff(db, appt.id, now=appt.end_at)


def test_no_show_only_after_start(client, db, world, clock):
    appt = book(db, world)
    url = f"/panel/appointments/{appt.id}/no-show"

    assert client.post(url, headers=auth(world.admin)).status_code == 409
    clock["now"] = appt.start_at
    response = client.post(url, headers=auth(world.admin))

    assert response.status_code == 200 and response.json()["status"] == "no_show"
    assert client.post(url, headers=auth(world.admin)).status_code == 409


def test_holds_are_not_visible_to_staff_actions(db, world):
    hold = hold_slot(db, world.service.id, world.ana.id, local(MONDAY, 10), now=NOW)

    with pytest.raises(NotFound):
        staff.cancel_by_staff(db, hold.id, now=NOW)
    with pytest.raises(NotFound):
        staff.mark_no_show(db, hold.id, now=NOW)


def test_customer_cancel_emails_the_barber_but_not_the_customer(db, world):
    appt = book(db, world)

    cancel_booking(db, appt, now=NOW)

    (item,) = notifications(db)
    assert item.template == "barber_cancelled" and item.recipient == "ana@test.local"
    subject, body = render(item)
    assert "cancelled" in subject
    assert "Pera" in body and appt.booking_reference in body and "u 10:00" in body


def test_reschedule_emails_the_old_barber_with_both_times(db, world):
    appt = book(db, world)

    reschedule_booking(db, appt, local(MONDAY, 15), world.boris.id, now=NOW)

    (item,) = notifications(db)
    assert item.template == "barber_moved" and item.recipient == "ana@test.local"
    _, body = render(item)
    assert "u 10:00" in body and "u 15:00" in body and "Boris" in body


def test_failed_reschedule_sends_nothing(db, world):
    appt = book(db, world)

    with pytest.raises(SlotUnavailable):
        reschedule_booking(db, appt, local(MONDAY, 8), now=NOW)

    assert notifications(db) == []


def test_cancel_from_management_link_delivers_barber_email(client, db, world):
    hold = hold_slot(db, world.service.id, world.ana.id, local(MONDAY, 10), now=NOW)
    token = confirm_booking(db, hold.id, "Pera", "pera@test.local", now=NOW).management_token
    db.commit()

    assert client.post(f"/manage/{token}/cancel").status_code == 200

    assert [m["To"] for m in FakeSMTP.sent] == ["ana@test.local"]


# ---------- radno vreme i odsustva ----------


def test_time_off_lists_conflicts_without_cancelling(client, db, world):
    inside = book(db, world, start=local(MONDAY, 10))
    book(db, world, start=local(MONDAY, 15), email="kasnije@test.local")

    # Vreme bez zone je lokalno vreme salona.
    response = client.post(
        f"/panel/employees/{world.ana.id}/time-off",
        headers=auth(world.admin),
        json={"start_at": f"{MONDAY}T09:00", "end_at": f"{MONDAY}T12:00", "reason": "Lekar"},
    )

    assert response.status_code == 201
    data = response.json()
    assert data["time_off"]["start_at"] == f"{MONDAY}T09:00+01:00"
    assert [a["id"] for a in data["conflicts"]] == [inside.id]
    db.refresh(inside)
    assert inside.status == AppointmentStatus.confirmed
    slots = find_available_slots(db, world.service.id, world.ana.id, MONDAY, MONDAY, now=NOW)
    assert min(s.start_at for s in slots) == local(MONDAY, 12)

    url = f"/panel/time-off/{data['time_off']['id']}"
    assert client.delete(url, headers=auth(world.admin)).status_code == 204
    assert client.delete(url, headers=auth(world.admin)).status_code == 404


def test_time_off_that_only_touches_buffer_is_not_a_conflict(db, world):
    appt = book(db, world)

    _, conflicts = staff.add_time_off(
        db, world.ana.id, appt.end_at, appt.end_at + timedelta(hours=1), now=NOW
    )

    assert conflicts == []


def test_time_off_must_end_after_it_starts(db, world):
    with pytest.raises(InvalidInput):
        staff.add_time_off(db, world.ana.id, local(MONDAY, 12), local(MONDAY, 12), now=NOW)
    with pytest.raises(NotFound):
        staff.add_time_off(db, world.admin.id, local(MONDAY, 9), local(MONDAY, 12), now=NOW)


def test_new_working_hours_report_appointments_that_no_longer_fit(client, db, world):
    morning = book(db, world, start=local(MONDAY, 9))
    book(db, world, start=local(MONDAY, 11), email="staje@test.local")

    response = client.put(
        f"/panel/employees/{world.ana.id}/working-hours",
        headers=auth(world.admin),
        json={"intervals": [{"weekday": 0, "start_time": "10:00", "end_time": "18:00"}]},
    )

    assert response.status_code == 200
    assert [a["id"] for a in response.json()["conflicts"]] == [morning.id]
    assert response.json()["working_hours"] == [
        {"barber_id": world.ana.id, "weekday": 0, "start_time": "10:00", "end_time": "18:00"}
    ]


@pytest.mark.parametrize(
    "intervals",
    [
        [(0, time(9), time(9))],
        [(7, time(9), time(10))],
        [(0, time(9), time(13)), (0, time(12), time(17))],
        [(0, time(13), time(17)), (0, time(9), time(13))],
    ],
)
def test_invalid_working_hours_keep_the_old_ones(db, world, intervals):
    before = len(staff.working_hours(db, world.ana.id))

    with pytest.raises(InvalidInput):
        staff.replace_working_hours(db, world.ana.id, intervals, now=NOW)

    assert len(staff.working_hours(db, world.ana.id)) == before


def test_conflicts_use_local_time_across_dst(db, world):
    """Posle prelaska na letnje računanje 09:00 po lokalnom je 07:00 UTC, ne 08:00."""
    monday = MONDAY + timedelta(weeks=17)  # 2027-04-05
    now = local(monday - timedelta(days=1), 8)
    appt = make_appointment(db, world.ana, world.service, local(monday, 9))

    assert appt.start_at.hour == 7
    assert staff.replace_working_hours(db, world.ana.id, [(0, time(9), time(10))], now=now) == []
    late = staff.replace_working_hours(db, world.ana.id, [(0, time(10), time(12))], now=now)
    assert late == [appt]


# ---------- usluge i osoblje ----------


def test_service_crud(client, world):
    headers = auth(world.admin)
    body = {"name": "Brijanje", "duration_minutes": 25, "price_eur": 9.5}

    created = client.post("/panel/services", headers=headers, json=body)
    assert created.status_code == 201 and created.json()["price_eur"] == 9.5
    assert client.post("/panel/services", headers=headers, json=body).status_code == 409

    url = f"/panel/services/{created.json()['id']}"
    updated = client.patch(url, headers=headers, json={"active": False, "price_eur": 11})
    assert updated.json()["active"] is False and updated.json()["price_eur"] == 11
    assert "Brijanje" not in [s["name"] for s in client.get("/services").json()["services"]]

    for bad in ({"duration_minutes": 0}, {"price_eur": -1}, {"name": "  "}, {"active": None}):
        assert client.patch(url, headers=headers, json=bad).status_code == 422


def test_create_and_edit_barber(client, world):
    headers = auth(world.admin)
    body = {
        "first_name": "Goran",
        "last_name": "Test",
        "email": "Goran@Test.local",
        "service_ids": [world.service.id],
    }

    created = client.post("/panel/employees", headers=headers, json=body)
    assert created.status_code == 201
    assert created.json()["email"] == "goran@test.local"
    assert created.json()["can_login"] is False
    assert created.json()["service_ids"] == [world.service.id]
    assert client.post("/panel/employees", headers=headers, json=body).status_code == 409

    url = f"/panel/employees/{created.json()['id']}"
    cleared = client.patch(url, headers=headers, json={"service_ids": []})
    assert cleared.json()["service_ids"] == []
    assert client.patch(url, headers=headers, json={"service_ids": [999]}).status_code == 422
    listed = client.get("/panel/employees", headers=headers).json()["employees"]
    assert "password_hash" not in listed[0] and len(listed) == 4


def test_admin_has_no_services_and_cannot_deactivate_self(client, world):
    headers = auth(world.admin)
    url = f"/panel/employees/{world.admin.id}"

    response = client.patch(url, headers=headers, json={"service_ids": [world.service.id]})
    assert response.status_code == 422
    assert client.patch(url, headers=headers, json={"active": False}).status_code == 409


def test_deactivating_barber_lists_upcoming_appointments(client, db, world):
    appt = book(db, world)

    response = client.patch(
        f"/panel/employees/{world.ana.id}", headers=auth(world.admin), json={"active": False}
    )

    assert [a["id"] for a in response.json()["conflicts"]] == [appt.id]
    db.refresh(appt)
    assert appt.status == AppointmentStatus.confirmed
