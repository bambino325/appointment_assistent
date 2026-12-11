"""Web kanal: /chat, kartice, javne rute za upravljanje rezervacijom, email potvrda."""

import json
import smtplib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.agent.orchestrator import Orchestrator, ToolEvent
from app.channels.cards import cards_from_events
from app.channels.ratelimit import RateLimiter
from app.channels.web import get_chat_limiter, get_orchestrator
from app.db import get_db, get_session_factory
from app.main import app
from app.mcp.server import create_server
from app.models import Appointment, AppointmentStatus, Notification, NotificationStatus
from app.routers.public import get_now
from tests.factories import MONDAY, NOW, make_employee, make_service
from tests.test_agent import ScriptedLLM, book, call, say

SESSION = "sess-0123456789abcdef"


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


@pytest.fixture
def world(db):
    service = make_service(db, name="Haircut", minutes=30, price="15.00")
    barber = make_employee(db, "Ana", services=(service,))
    db.commit()
    return service, barber


@pytest.fixture
def make_client(session_factory):
    def build(llm=None, limit=100):
        def override_db():
            with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_session_factory] = lambda: session_factory
        app.dependency_overrides[get_now] = lambda: NOW
        limiter = RateLimiter(limit)
        app.dependency_overrides[get_chat_limiter] = lambda: limiter
        if llm is not None:
            server = create_server(session_factory, clock=lambda: NOW)
            agent = Orchestrator(llm, server, session_factory, clock=lambda: NOW)
            app.dependency_overrides[get_orchestrator] = lambda: agent
        return TestClient(app)

    yield build
    app.dependency_overrides.clear()


def post_chat(client, text, session=SESSION):
    return client.post("/chat", json={"session_id": session, "message": text})


# ---------- /chat ----------


def test_chat_returns_reply_and_cards_from_tool_results(make_client, world):
    service, _ = world
    llm = ScriptedLLM(
        call("find_available_slots", service_id=service.id, date_from=MONDAY.isoformat(), limit=2),
        say("Imam dva termina."),
    )
    response = post_chat(make_client(llm), "Šišanje sutra")

    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "Imam dva termina."
    assert [c["type"] for c in body["cards"]] == ["slots"]
    assert len(body["cards"][0]["slots"]) == 2 and body["cards"][0]["slots"][0]["barber"] == "Ana"


def test_chat_session_keeps_history_and_is_isolated(make_client, world, session_factory):
    llm = ScriptedLLM(say("Prvi"), say("Drugi"), say("Treći"))
    client = make_client(llm)

    post_chat(client, "jedan")
    post_chat(client, "dva")
    post_chat(client, "tri", session="other-session-0123456789")

    assert [m["content"] for m in llm.seen[1] if m["role"] == "user"] == ["jedan", "dva"]
    assert [m["content"] for m in llm.seen[2] if m["role"] == "user"] == ["tri"]


@pytest.mark.parametrize(
    "payload",
    [
        {"session_id": "kratko", "message": "hi"},  # sesija prekratka (pogodiva)
        {"session_id": SESSION, "message": "   "},
        {"session_id": SESSION, "message": "x" * 1001},
        {"session_id": "ima razmak i ne sme!!", "message": "hi"},
    ],
)
def test_chat_validates_input(make_client, world, payload):
    client = make_client(ScriptedLLM(say("ok")))
    assert client.post("/chat", json=payload).status_code == 422


def test_chat_rate_limit(make_client, world):
    client = make_client(ScriptedLLM(*[say("ok")] * 5), limit=2)

    codes = [post_chat(client, "hi").status_code for _ in range(3)]

    assert codes == [200, 200, 429]


def test_chat_reports_llm_outage_as_503(make_client, world):
    from app.agent.llm import LLMError

    class Down:
        async def chat(self, messages, tools, on_text=None):
            raise LLMError("ollama nije pokrenut")

    client = make_client(Down())
    response = post_chat(client, "hi")

    assert response.status_code == 503 and "nije dostupan" in response.json()["detail"]
    # Isto u strimu, i sesija posle greške nije ostala zauzeta.
    for _ in range(2):
        (event,) = stream_events(client, "hi")
        assert event["type"] == "error" and event["status"] == 503


def stream_events(client, text, session=SESSION):
    response = client.post("/chat/stream", json={"session_id": session, "message": text})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in response.text.splitlines()]


def test_chat_stream_sends_progress_then_reply_with_cards(make_client, world):
    service, _ = world
    llm = ScriptedLLM(
        call("find_available_slots", service_id=service.id, date_from=MONDAY.isoformat(), limit=2),
        say("Imam dva termina."),
    )

    events = stream_events(make_client(llm), "Šišanje sutra")

    assert [e["type"] for e in events] == ["status", "delta", "delta", "done"]
    assert events[0]["tool"] == "find_available_slots"
    assert events[1]["text"] + events[2]["text"] == events[-1]["reply"] == "Imam dva termina."
    assert [c["type"] for c in events[-1]["cards"]] == ["slots"]


def test_chat_stream_shares_the_rate_limit(make_client, world):
    client = make_client(ScriptedLLM(*[say("ok")] * 3), limit=1)
    stream_events(client, "hi")

    response = client.post("/chat/stream", json={"session_id": SESSION, "message": "hi"})

    assert response.status_code == 429


# ---------- kartice ----------


def event(name, result, error=False, **args):
    return ToolEvent(name, args, result if isinstance(result, str) else json.dumps(result), error)


BOOKING = {"booking_reference": "TC-ABC234", "status": "held", "service": "Haircut"}


def test_cards_keep_latest_stage_only():
    events = [
        event("find_available_slots", {"slots": [{"barber": "Ana"}]}),
        event("hold_slot", {"hold_id": 1, "booking": BOOKING, "expires_at": "x"}),
    ]
    assert [c["type"] for c in cards_from_events(events)] == ["confirm"]

    events.append(
        event("confirm_booking", {"booking": BOOKING, "manage_url": "http://x/booking/t", "management_token": "t"})
    )
    cards = cards_from_events(events)
    assert [c["type"] for c in cards] == ["booked"] and cards[0]["manage_url"] == "http://x/booking/t"


def test_cards_ignore_errors_empty_slots_and_garbage():
    events = [
        event("find_available_slots", {"slots": []}),
        event("hold_slot", "ERROR [slot_unavailable] zauzeto", error=True),
        event("list_services", "not json"),
    ]
    assert cards_from_events(events) == []


def test_catalog_cards_only_before_slots():
    services = event("list_services", {"services": [{"id": 1, "name": "Haircut"}]})
    barbers = event("list_employees", {"barbers": [{"id": 1, "name": "Ana"}]})

    assert [c["type"] for c in cards_from_events([services])] == ["services"]
    assert cards_from_events([services, barbers]) == [
        {"type": "barbers", "barbers": [{"id": 1, "name": "Ana"}]}
    ]
    slots = event("find_available_slots", {"slots": [{"barber": "Ana"}]})
    assert [c["type"] for c in cards_from_events([services, barbers, slots])] == ["slots"]


def test_barbers_of_a_service(make_client, world, db):
    service, barber = world
    make_employee(db, "Bez usluge", services=())
    db.commit()
    client = make_client()

    response = client.get(f"/services/{service.id}/barbers")

    assert response.json() == {"barbers": [{"id": barber.id, "name": "Ana"}]}
    assert client.get("/services/999999/barbers").status_code == 404


def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(2, 60, clock=lambda: now[0])

    assert [limiter.allow("a"), limiter.allow("a"), limiter.allow("a")] == [True, True, False]
    assert limiter.allow("b")
    now[0] = 61
    assert limiter.allow("a")


# ---------- email potvrda ----------


def test_confirmation_email_is_queued_sent_and_token_scrubbed(make_client, world, session_factory, db):
    service, barber = world
    _, token = book(session_factory, service, barber)  # kroz MCP, send_notifications=False

    item = db.scalar(select(Notification).where(Notification.template == "booking_confirmed"))
    assert item is not None and item.recipient == "pera@test.local"
    assert item.payload["manage_url"].endswith(f"/booking/{token}")

    from app.notifications import send_pending

    assert send_pending(db) == 1
    db.commit()
    message = FakeSMTP.sent[0]
    text = message.get_content()
    assert f"/booking/{token}" in text and "ponedeljak, 7. decembar 2026. u 10:00" in text
    assert "confirmed" in message["Subject"]
    db.expire_all()
    assert item.status == NotificationStatus.sent and "manage_url" not in item.payload


# ---------- /manage ----------


def test_manage_shows_booking_and_cancels(make_client, world, session_factory, db):
    service, barber = world
    ref, token = book(session_factory, service, barber)
    client = make_client()

    shown = client.get(f"/manage/{token}")
    assert shown.status_code == 200
    assert shown.json()["booking_reference"] == ref and shown.json()["can_change"] is True

    cancelled = client.post(f"/manage/{token}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert client.get(f"/manage/{token}").json()["can_change"] is False
    assert client.post(f"/manage/{token}/cancel").status_code == 409  # već otkazano


def test_manage_rejects_unknown_token_without_details(make_client, world):
    client = make_client()
    for path in ("", "/slots"):
        response = client.get(f"/manage/ne-postoji-token{path}")
        assert response.status_code == 404 and "TC-" not in response.text
    assert client.post("/manage/ne-postoji-token/cancel").status_code == 404


def test_manage_reschedule_creates_new_booking_and_emails_new_link(make_client, world, session_factory, db):
    service, barber = world
    _, token = book(session_factory, service, barber)
    client = make_client()

    slots = client.get(f"/manage/{token}/slots", params={"date_from": MONDAY.isoformat()}).json()["slots"]
    target = next(s for s in slots if s["start_at"].startswith(f"{MONDAY.isoformat()}T15:00"))
    moved = client.post(f"/manage/{token}/reschedule", json={"start_at": target["start_at"], "barber_id": barber.id})

    assert moved.status_code == 200
    body = moved.json()
    assert body["start_at"].startswith(f"{MONDAY.isoformat()}T15:00") and "/booking/" in body["manage_url"]
    new_token = body["manage_url"].rsplit("/", 1)[1]
    assert new_token != token
    db.expire_all()
    statuses = sorted(a.status.value for a in db.scalars(select(Appointment)))
    assert statuses == ["cancelled", "confirmed"]
    assert any("moved" in m["Subject"] for m in FakeSMTP.sent)  # mejl o pomeranju je poslat
    assert client.get(f"/manage/{new_token}").json()["can_change"] is True


def test_manage_reschedule_to_taken_slot_keeps_old_booking(make_client, world, session_factory, db):
    service, barber = world
    _, token = book(session_factory, service, barber)  # 10:00
    client = make_client()

    response = client.post(
        f"/manage/{token}/reschedule", json={"start_at": f"{MONDAY.isoformat()}T03:00", "barber_id": barber.id}
    )

    assert response.status_code in (409, 422)
    db.expire_all()
    assert [a.status for a in db.scalars(select(Appointment))] == [AppointmentStatus.confirmed]


def test_services_endpoint(make_client, world):
    body = make_client().get("/services").json()
    assert body["services"][0]["name"] == "Haircut" and body["services"][0]["price_eur"] == 15.0
