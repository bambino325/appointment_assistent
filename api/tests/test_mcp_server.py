import asyncio
from datetime import timedelta

import pytest
from fastmcp import Client
from sqlalchemy import select

from app.mcp.server import create_server
from app.models import Appointment, AppointmentStatus, Notification, WaitlistEntry
from tests.factories import NOW, MONDAY, local, make_appointment, make_employee, make_service

MONDAY_ISO = MONDAY.isoformat()


@pytest.fixture
def world(db):
    service = make_service(db, name="Haircut", minutes=30, price="15.00")
    barber = make_employee(db, "Ana", services=(service,))
    db.commit()
    return service, barber


@pytest.fixture
def server(session_factory, world):
    return create_server(session_factory, clock=lambda: NOW, send_notifications=False)


def call(server, name, **args):
    """Poziva alat; vraća (is_error, podaci ili tekst greške)."""

    async def run():
        async with Client(server) as client:
            result = await client.call_tool(name, args, raise_on_error=False)
            if result.is_error:
                return True, result.content[0].text
            return False, result.structured_content

    return asyncio.run(run())


def ok(server, name, **args):
    is_error, data = call(server, name, **args)
    assert not is_error, data
    return data


def book_via_tools(server, service, barber, start="10:00", email="pera@test.local"):
    hold = ok(server, "hold_slot", service_id=service.id, barber_id=barber.id, start_at=f"{MONDAY_ISO}T{start}")
    return ok(server, "confirm_booking", hold_id=hold["hold_id"], customer_name="Pera Perić", email=email)


def test_exposes_the_planned_tools(server):
    async def names():
        async with Client(server) as client:
            return {t.name for t in await client.list_tools()}

    assert asyncio.run(names()) == {
        "list_services", "list_employees", "resolve_datetime", "find_available_slots",
        "hold_slot", "confirm_booking", "request_verification", "verify_code",
        "get_booking", "cancel_booking", "reschedule_booking", "join_waitlist",
    }  # fmt: skip


def test_catalog_tools(server, world):
    service, barber = world

    services = ok(server, "list_services")["services"]
    barbers = ok(server, "list_employees", service_id=service.id)["barbers"]

    assert services == [
        {"id": service.id, "name": "Haircut", "name_sr": "Šišanje", "description": None,
         "duration_minutes": 30, "price_eur": 15.0}
    ]
    assert barbers == [{"id": barber.id, "name": "Ana"}]


def test_resolve_datetime_uses_server_clock(server):
    data = ok(server, "resolve_datetime", text="sutra posle 5")  # NOW je nedelja

    assert data["date_from"] == MONDAY_ISO
    assert data["not_before"] == "17:00" and data["not_after"] is None
    assert data["today"] == "2026-12-06"


def test_find_available_slots_returns_local_iso_times(server, world):
    service, _ = world

    data = ok(server, "find_available_slots", service_id=service.id, date_from=MONDAY_ISO,
              not_before="15:00", not_after="15:30", limit=2)  # fmt: skip

    assert [s["start_at"] for s in data["slots"]] == [f"{MONDAY_ISO}T15:00+01:00", f"{MONDAY_ISO}T15:15+01:00"]
    assert data["slots"][0]["barber"] == "Ana"


def test_full_booking_flow(server, world, db):
    service, barber = world

    slots = ok(server, "find_available_slots", service_id=service.id, date_from=MONDAY_ISO)["slots"]
    hold = ok(server, "hold_slot", service_id=service.id, barber_id=barber.id, start_at=slots[0]["start_at"])
    assert hold["booking"]["status"] == "held"
    confirmed = ok(server, "confirm_booking", hold_id=hold["hold_id"], customer_name="Pera Perić", email="pera@test.local")

    assert confirmed["booking"]["status"] == "confirmed"
    assert confirmed["booking"]["customer_email"] == "pera@test.local"
    assert "customer_phone" not in confirmed["booking"]
    # email je obavezan: bez njega alat vraća grešku, ne rezervaciju
    assert call(server, "confirm_booking", hold_id=hold["hold_id"], customer_name="Pera")[0]
    assert confirmed["management_token"]
    stored = db.scalar(select(Appointment).where(Appointment.booking_reference == confirmed["booking"]["booking_reference"]))
    assert stored.status == AppointmentStatus.confirmed


def test_naive_start_is_read_as_salon_time(server, world):
    service, barber = world

    hold = ok(server, "hold_slot", service_id=service.id, barber_id=barber.id, start_at=f"{MONDAY_ISO}T10:00")

    assert hold["booking"]["start_at"] == f"{MONDAY_ISO}T10:00+01:00"


def test_errors_are_returned_with_code(server, world):
    service, barber = world
    book_via_tools(server, service, barber)

    taken = call(server, "hold_slot", service_id=service.id, barber_id=barber.id, start_at=f"{MONDAY_ISO}T10:00")
    bad_date = call(server, "find_available_slots", service_id=service.id, date_from="sutra")
    expired = call(server, "confirm_booking", hold_id=9999, customer_name="X", email="x@test.local")

    assert taken == (True, "[slot_unavailable] Termin nije dostupan")
    assert bad_date[0] and bad_date[1].startswith("[invalid_input]")
    assert expired[0] and expired[1].startswith("[hold_expired]")


def test_booking_management_requires_valid_token(server, world, db):
    service, barber = world
    booked = book_via_tools(server, service, barber)
    ref, token = booked["booking"]["booking_reference"], booked["management_token"]

    assert call(server, "get_booking", booking_reference=ref, access_token="pogresan")[1].startswith("[not_authorized]")
    assert call(server, "cancel_booking", booking_reference=ref, access_token="")[1].startswith("[not_authorized]")
    assert call(server, "cancel_booking", booking_reference="TC-NEMA00", access_token=token)[1].startswith("[not_authorized]")
    db.expire_all()
    assert db.scalar(select(Appointment.status).where(Appointment.booking_reference == ref)) == AppointmentStatus.confirmed

    assert ok(server, "get_booking", booking_reference=ref, access_token=token)["booking"]["customer_name"] == "Pera Perić"
    assert ok(server, "cancel_booking", booking_reference=ref, access_token=token)["booking"]["status"] == "cancelled"


def test_reschedule_with_token(server, world):
    service, barber = world
    booked = book_via_tools(server, service, barber)

    moved = ok(server, "reschedule_booking", booking_reference=booked["booking"]["booking_reference"],
               access_token=booked["management_token"], new_start_at=f"{MONDAY_ISO}T15:00")  # fmt: skip

    assert moved["booking"]["start_at"] == f"{MONDAY_ISO}T15:00+01:00"
    assert moved["booking"]["booking_reference"] != booked["booking"]["booking_reference"]
    assert moved["management_token"] != booked["management_token"]


def test_otp_flow_gives_access_without_token(server, world, db):
    service, barber = world
    ref = book_via_tools(server, service, barber)["booking"]["booking_reference"]

    ok(server, "request_verification", booking_reference=ref, contact="PERA@test.local")
    code = db.scalar(select(Notification.payload).where(Notification.template == "otp"))["code"]

    assert call(server, "verify_code", booking_reference=ref, contact="pera@test.local", code="000000")[1].startswith("[not_authorized]")
    grant = ok(server, "verify_code", booking_reference=ref, contact="pera@test.local", code=code)["access_token"]

    assert ok(server, "get_booking", booking_reference=ref, access_token=grant)["booking"]["status"] == "confirmed"
    other = book_via_tools(server, service, barber, start="11:00", email="druga@test.local")
    other_ref = other["booking"]["booking_reference"]
    assert call(server, "get_booking", booking_reference=other_ref, access_token=grant)[1].startswith("[not_authorized]")
    assert ok(server, "cancel_booking", booking_reference=ref, access_token=grant)["booking"]["status"] == "cancelled"
    # kod je jednokratan
    assert call(server, "verify_code", booking_reference=ref, contact="pera@test.local", code=code)[0]


def test_wrong_contact_sends_no_code_and_reveals_nothing(server, world, db):
    service, barber = world
    ref = book_via_tools(server, service, barber)["booking"]["booking_reference"]

    real = ok(server, "request_verification", booking_reference=ref, contact="neko@drugi.local")
    unknown = ok(server, "request_verification", booking_reference="TC-NEMA00", contact="neko@drugi.local")

    assert real == unknown
    assert db.scalar(select(Notification.id).where(Notification.template == "otp")) is None


def test_otp_locks_after_too_many_wrong_attempts(server, world, db):
    service, barber = world
    ref = book_via_tools(server, service, barber)["booking"]["booking_reference"]
    ok(server, "request_verification", booking_reference=ref, contact="pera@test.local")
    code = db.scalar(select(Notification.payload).where(Notification.template == "otp"))["code"]

    for _ in range(5):
        assert call(server, "verify_code", booking_reference=ref, contact="pera@test.local", code="111111")[0]

    # Čak ni ispravan kod više ne prolazi: pokušaji su se brojali i pored greške.
    assert call(server, "verify_code", booking_reference=ref, contact="pera@test.local", code=code)[0]


def test_grant_expires(session_factory, world):
    service, barber = world
    clock = {"now": NOW}
    server = create_server(session_factory, clock=lambda: clock["now"], send_notifications=False)
    ref = book_via_tools(server, service, barber)["booking"]["booking_reference"]
    ok(server, "request_verification", booking_reference=ref, contact="pera@test.local")
    with session_factory() as s:
        code = s.scalar(select(Notification.payload).where(Notification.template == "otp"))["code"]
    grant = ok(server, "verify_code", booking_reference=ref, contact="pera@test.local", code=code)["access_token"]

    clock["now"] = NOW + timedelta(minutes=16)

    assert call(server, "get_booking", booking_reference=ref, access_token=grant)[1].startswith("[not_authorized]")


def test_join_waitlist(server, world, db):
    service, _ = world

    data = ok(server, "join_waitlist", service_id=service.id, date_from=MONDAY_ISO, date_to=MONDAY_ISO,
              customer_name="Pera", email="pera@test.local", not_before="17:00")  # fmt: skip

    entry = db.get(WaitlistEntry, data["waitlist_id"])
    assert entry.time_pref == {"not_before": "17:00", "not_after": None}
    args = dict(service_id=service.id, date_from=MONDAY_ISO, date_to=MONDAY_ISO, customer_name="Pera")
    assert call(server, "join_waitlist", **args)[0]  # email je obavezan argument
    assert call(server, "join_waitlist", email="", **args)[1].startswith("[invalid_input]")
    assert call(server, "join_waitlist", email="nije-mejl", **args)[1].startswith("[invalid_input]")


def test_otp_requests_are_limited_per_booking(server, world, db):
    service, barber = world
    ref = book_via_tools(server, service, barber)["booking"]["booking_reference"]

    results = [
        ok(server, "request_verification", booking_reference=ref, contact="pera@test.local") for _ in range(6)
    ]

    assert all(r == results[0] for r in results)  # odgovor je uvek isti
    sent = db.scalars(select(Notification).where(Notification.template == "otp")).all()
    assert len(sent) == 3  # ostali zahtevi su tiho odbijeni
