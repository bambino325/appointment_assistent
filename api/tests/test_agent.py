import asyncio
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.agent.llm import LLMError, LLMReply, OpenAICompatClient, ToolCall, parse_message
from app.agent.orchestrator import FALLBACK_REPLY, Orchestrator
from app.mcp.server import create_server
from app.models import Appointment, AppointmentStatus, Message
from tests.factories import MONDAY, NOW, make_employee, make_service

MONDAY_ISO = MONDAY.isoformat()


class ScriptedLLM:
    """Vraća unapred pripremljene odgovore i pamti šta je dobio."""

    def __init__(self, *replies: LLMReply):
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    async def chat(self, messages, tools, on_text=None):
        self.seen.append(json.loads(json.dumps(messages)))
        assert tools, "alati moraju da stignu do modela"
        reply = self.replies.pop(0) if self.replies else LLMReply("(kraj skripte)")
        if on_text and reply.content:  # kao strim: tekst stiže u dva dela
            half = len(reply.content) // 2
            for part in (reply.content[:half], reply.content[half:]):
                if part:
                    on_text(part)
        return reply


def say(text):
    return LLMReply(text)


def call(name, call_id="c1", **args):
    return LLMReply("", [ToolCall(call_id, name, json.dumps(args))])


def calls(*items):
    return LLMReply("", [ToolCall(f"c{i}", n, json.dumps(a)) for i, (n, a) in enumerate(items)])


@pytest.fixture
def world(db):
    service = make_service(db, name="Haircut", minutes=30, price="15.00")
    barber = make_employee(db, "Ana", services=(service,))
    db.commit()
    return service, barber


def make_agent(session_factory, llm, **kwargs):
    server = create_server(session_factory, clock=lambda: NOW, send_notifications=False)
    return Orchestrator(llm, server, session_factory, clock=lambda: NOW, **kwargs)


def turn(agent, text, **kwargs):
    return asyncio.run(agent.run_turn(text, **kwargs))


def test_plain_reply_is_persisted(session_factory, world, db):
    agent = make_agent(session_factory, ScriptedLLM(say("Zdravo!")))

    result = turn(agent, "Zdravo")

    assert result.reply == "Zdravo!" and result.tool_events == []
    rows = db.scalars(select(Message).where(Message.conversation_id == result.conversation_id).order_by(Message.id)).all()
    assert [r.content["role"] for r in rows] == ["user", "assistant"]


def test_system_prompt_has_local_date(session_factory, world):
    llm = ScriptedLLM(say("ok"))
    turn(make_agent(session_factory, llm), "hi")

    system = llm.seen[0][0]
    assert system["role"] == "system" and "Sunday 2026-12-06 09:00" in system["content"]


def test_tool_loop_feeds_results_back(session_factory, world):
    llm = ScriptedLLM(call("list_services"), say("Šišanje košta 15 EUR."))
    agent = make_agent(session_factory, llm)

    result = turn(agent, "Koje usluge imate?")

    assert result.reply == "Šišanje košta 15 EUR."
    assert [(e.name, e.is_error) for e in result.tool_events] == [("list_services", False)]
    tool_message = llm.seen[1][-1]
    assert tool_message["role"] == "tool" and "Haircut" in tool_message["content"]
    assert llm.seen[1][-2]["tool_calls"][0]["function"]["name"] == "list_services"


def test_booking_needs_customer_confirmation_in_a_later_turn(session_factory, world, db):
    service, barber = world
    start = f"{MONDAY_ISO}T10:00"
    llm = ScriptedLLM(
        # Krug 1: model pokušava da preskoči potvrdu mušterije.
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=start),
        call("confirm_booking", "c2", hold_id=1, customer_name="Pera", email="pera@test.local"),
        say("Potvrđujete li termin?"),
        # Krug 2: mušterija je rekla da.
        call("confirm_booking", "c3", hold_id=1, customer_name="Pera", email="pera@test.local"),
        say("Gotovo, TC-..."),
    )
    agent = make_agent(session_factory, llm)

    first = turn(agent, "Zakazi mi sutra u 10, Pera, pera@test.local")
    assert [(e.name, e.is_error) for e in first.tool_events] == [("hold_slot", False), ("confirm_booking", True)]
    assert "needs_user_confirmation" in first.tool_events[1].result
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.held

    second = turn(agent, "Da", conversation_id=first.conversation_id)
    db.expire_all()

    assert second.tool_events[0].is_error is False
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.confirmed


def test_declined_customer_cannot_be_confirmed_even_if_model_tries(session_factory, world, db):
    service, barber = world
    start = f"{MONDAY_ISO}T10:00"
    llm = ScriptedLLM(
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=start),
        say("Potvrđujete li termin?"),
        # Krug 2: mušterija odustaje, a model ipak zove confirm_booking.
        call("confirm_booking", "c2", hold_id=1, customer_name="Pera", email="pera@test.local"),
        say("U redu, ništa nije zakazano."),
    )
    agent = make_agent(session_factory, llm)
    first = turn(agent, "Zakazi mi sutra u 10, Pera, pera@test.local")

    second = turn(agent, "Ne, odustajem", conversation_id=first.conversation_id)
    db.expire_all()

    assert [(e.name, e.is_error) for e in second.tool_events] == [("confirm_booking", True)]
    assert "not_confirmed" in second.tool_events[0].result
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.held  # nije potvrđeno


def test_contact_details_alone_do_not_confirm_a_held_slot(session_factory, world, db):
    service, barber = world
    llm = ScriptedLLM(
        # Krug 1: hold bez imena i kontakta.
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=f"{MONDAY_ISO}T10:00"),
        say("Treba mi ime i kontakt."),
        # Krug 2: mušterija daje samo podatke, model odmah zove confirm_booking.
        call("confirm_booking", "c2", hold_id=1, customer_name="Ana", email="ana@test.local"),
        say("Potvrđujete li?"),
    )
    agent = make_agent(session_factory, llm)
    first = turn(agent, "Šišanje sutra u 10")

    second = turn(agent, "Ana Anić, ana@test.local", conversation_id=first.conversation_id)
    db.expire_all()

    assert "not_confirmed" in second.tool_events[0].result
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.held


def test_invented_customer_name_is_refused(session_factory, world, db):
    service, barber = world
    args = {"hold_id": 1, "email": "pera@test.local"}
    llm = ScriptedLLM(
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=f"{MONDAY_ISO}T10:00"),
        say("Potvrđujete li?"),
        # Krug 2: model upisuje ime frizera kao ime mušterije.
        call("confirm_booking", "c2", customer_name="Ana", **args),
        say("Kako se zovete?"),
        # Krug 3: mušterija je rekla ime iz forme.
        call("confirm_booking", "c3", customer_name="Pera", **args),
        say("Gotovo."),
    )
    agent = make_agent(session_factory, llm)
    first = turn(agent, "Biram termin: Ana, ponedeljak u 10:00")

    second = turn(agent, "Da, potvrđujem", conversation_id=first.conversation_id)
    assert "name_not_given" in second.tool_events[0].result
    db.expire_all()
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.held

    third = turn(agent, "Da, potvrđujem. Ime: Pera, email: pera@test.local", conversation_id=first.conversation_id)
    db.expire_all()
    assert third.tool_events[0].is_error is False
    assert db.scalar(select(Appointment.customer_name)) == "Pera"


def test_cyrillic_is_converted_to_latin_both_ways(session_factory, world, db):
    llm = ScriptedLLM(say("Здраво! Како могу да помогнем?"))
    agent = make_agent(session_factory, llm)

    result = turn(agent, "Желим шишање")

    assert llm.seen[0][-1]["content"] == "Želim šišanje"
    assert result.reply == "Zdravo! Kako mogu da pomognem?"


def book(session_factory, service, barber):
    """Direktno kroz MCP, mimo agenta: vraća (referenca, token)."""
    from fastmcp import Client

    async def run():
        async with Client(create_server(session_factory, clock=lambda: NOW, send_notifications=False)) as c:
            hold = await c.call_tool("hold_slot", {"service_id": service.id, "barber_id": barber.id, "start_at": f"{MONDAY_ISO}T10:00"})
            done = await c.call_tool("confirm_booking", {"hold_id": hold.structured_content["hold_id"], "customer_name": "Pera", "email": "pera@test.local"})
            return done.structured_content["booking"]["booking_reference"], done.structured_content["management_token"]

    return asyncio.run(run())


def test_cancel_requires_showing_the_booking_first(session_factory, world, db):
    service, barber = world
    ref, token = book(session_factory, service, barber)
    args = {"booking_reference": ref, "access_token": token}
    llm = ScriptedLLM(
        call("cancel_booking", **args),  # krug 1: odmah otkazivanje, bez prikaza
        say("Da li ste sigurni?"),
        call("get_booking", **args),  # krug 2: prikaz
        say("Ovo je vaš termin. Otkazati?"),
        call("cancel_booking", **args),  # krug 3: posle "da"
        say("Otkazano."),
    )
    agent = make_agent(session_factory, llm)

    first = turn(agent, f"Otkazi {ref}, token {token}")
    assert first.tool_events[0].is_error and "needs_user_confirmation" in first.tool_events[0].result
    db.expire_all()
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.confirmed

    second = turn(agent, "Da, otkazi", conversation_id=first.conversation_id)
    assert second.tool_events[0].name == "get_booking" and not second.tool_events[0].is_error
    assert second.tool_events[0].is_error is False

    third = turn(agent, "Da", conversation_id=first.conversation_id)
    assert [e.is_error for e in third.tool_events] == [False]
    db.expire_all()
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.cancelled


def test_cancel_with_wrong_token_is_refused_by_backend(session_factory, world, db):
    service, barber = world
    ref, _ = book(session_factory, service, barber)
    args = {"booking_reference": ref, "access_token": "pogresan"}
    llm = ScriptedLLM(call("get_booking", **args), say("Ne mogu."), call("cancel_booking", **args), say("Ne mogu."))
    agent = make_agent(session_factory, llm)

    first = turn(agent, "pokazi")
    second = turn(agent, "otkazi", conversation_id=first.conversation_id)

    assert "[not_authorized]" in first.tool_events[0].result
    assert "needs_user_confirmation" in second.tool_events[0].result  # get_booking nije uspeo, pa ni otkazivanje
    db.expire_all()
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.confirmed


def test_bad_arguments_and_unknown_tools_are_reported_to_the_model(session_factory, world):
    llm = ScriptedLLM(
        LLMReply("", [ToolCall("a", "list_services", "{not json")]),
        LLMReply("", [ToolCall("b", "drop_database", "{}")]),
        LLMReply("", [ToolCall("c", "list_employees", json.dumps({"service_id": "abc"}))]),
        say("Izvinite."),
    )

    result = turn(make_agent(session_factory, llm), "hi")

    assert [e.is_error for e in result.tool_events] == [True, True, True]
    assert result.tool_events[0].result.startswith("ERROR Invalid JSON")
    assert result.reply == "Izvinite."


def test_step_limit_returns_fallback(session_factory, world):
    llm = ScriptedLLM(*[call("list_services", f"c{i}") for i in range(10)])

    result = turn(make_agent(session_factory, llm, max_steps=3), "hi")

    assert result.reply == FALLBACK_REPLY and len(result.tool_events) == 3


def test_history_is_replayed_and_trimmed_to_start_at_a_user_message(session_factory, world):
    llm = ScriptedLLM(call("list_services"), say("Prvi."), say("Drugi."))
    agent = make_agent(session_factory, llm, history_limit=3)

    first = turn(agent, "Prvo pitanje", external_id="web-1")
    second = turn(agent, "Drugo pitanje", external_id="web-1")

    assert first.conversation_id == second.conversation_id
    context = llm.seen[2]  # system + najviše 3 poslednje poruke, počev od poruke mušterije
    assert context[0]["role"] == "system"
    assert context[1] == {"role": "user", "content": "Drugo pitanje"}  # istorija je odsečena do tu


def test_parse_message_strips_thinking_and_normalizes_arguments():
    reply = parse_message({
        "content": "<think>hmm</think>Zdravo",
        "tool_calls": [{"id": "x", "function": {"name": "list_services", "arguments": {"a": 1}}}],
    })  # fmt: skip

    assert reply.content == "Zdravo"
    assert reply.tool_calls == [ToolCall("x", "list_services", '{"a": 1}')]


def test_openai_client_request_and_errors():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"], seen["auth"] = json.loads(request.content), request.headers["authorization"]
        if seen["body"]["model"] == "broken":
            return httpx.Response(500)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Zdravo", "tool_calls": None}}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OpenAICompatClient("http://llm/v1/", "m", "key", 0.1, "none", http=http)

    reply = asyncio.run(client.chat([{"role": "user", "content": "hi"}], [{"type": "function"}]))

    assert reply == LLMReply("Zdravo", [])
    assert seen["body"]["reasoning_effort"] == "none" and seen["body"]["temperature"] == 0.1
    assert seen["auth"] == "Bearer key"
    with pytest.raises(LLMError):
        asyncio.run(OpenAICompatClient("http://llm/v1", "broken", http=http).chat([], []))


def test_turn_reports_progress_events(session_factory, world):
    llm = ScriptedLLM(
        # Model prvo nešto napiše pa pozove alat: taj tekst nije odgovor.
        LLMReply("Proveravam.", [ToolCall("c1", "list_services", "{}")]),
        say("Шишање"),
    )
    seen: list[dict] = []

    result = turn(make_agent(session_factory, llm), "usluge?", on_event=seen.append)

    assert [e["type"] for e in seen] == ["delta", "delta", "reset", "status", "delta", "delta"]
    assert seen[3] == {"type": "status", "tool": "list_services"}
    assert "".join(e["text"] for e in seen[4:]) == "Šišanje" == result.reply


def sse(*chunks, done=True):
    lines = [f"data: {json.dumps(c)}" for c in chunks] + (["data: [DONE]"] if done else [])
    return "\n\n".join(lines) + "\n\n"


def delta(finish=None, **fields):
    return {"choices": [{"delta": fields, "finish_reason": finish}]}


def stream_chat(body: str):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, text=body)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    parts: list[str] = []
    reply = asyncio.run(OpenAICompatClient("http://llm/v1", "m", http=http).chat([], [], parts.append))
    assert seen["body"]["stream"] is True
    return reply, parts


def test_streamed_text_arrives_in_parts_without_thinking():
    chunks = [delta(content=c) for c in ("<thi", "nk>hmm</th", "ink>\n", "Zdra", "vo <", "3")]

    reply, parts = stream_chat(sse(*chunks, delta(finish="stop")))

    assert reply == LLMReply("Zdravo <3", [])
    assert parts == ["Zdra", "vo ", "<3"]


def test_streamed_tool_calls_are_assembled():
    first = {"index": 0, "id": "a", "function": {"name": "list_employees", "arguments": '{"service'}}
    rest = {"index": 0, "function": {"arguments": '_id": 1}'}}
    # Drugi poziv sa istim `index`, ali drugim id-jem (neki serveri tako šalju).
    other = {"index": 0, "id": "b", "function": {"name": "list_services", "arguments": "{}"}}

    reply, parts = stream_chat(sse(*[delta(tool_calls=[c]) for c in (first, rest, other)], delta(finish="tool_calls")))

    assert reply.tool_calls == [
        ToolCall("a", "list_employees", '{"service_id": 1}'),
        ToolCall("b", "list_services", "{}"),
    ]
    assert parts == []


@pytest.mark.parametrize("body", [sse(delta(content="Zdra"), done=False), sse({"error": "nema memorije"})])
def test_broken_stream_is_an_llm_error(body):
    with pytest.raises(LLMError):
        stream_chat(body)
