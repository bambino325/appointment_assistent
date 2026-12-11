"""Glasovni kanal: email koji je STT čuo mora da se ispiše i da ga mušterija potvrdi."""

from sqlalchemy import select

from app.agent.confirmation import email_was_confirmed
from app.models import Appointment, AppointmentStatus
from tests.factories import MONDAY
from tests.test_agent import ScriptedLLM, call, make_agent, say, turn, world  # noqa: F401 - fixture

START = f"{MONDAY.isoformat()}T10:00"


def asst(text):
    return {"role": "assistant", "content": text}


def user(text):
    return {"role": "user", "content": text}


# ---------- čista funkcija ----------


def test_email_shown_and_agreed_is_confirmed():
    history = [user("pera at test dot local"), asst("Is pera@test.local correct?"), user("Yes")]
    assert email_was_confirmed("pera@test.local", history)
    assert email_was_confirmed("PERA@test.LOCAL", history)  # velika slova ne smetaju


def test_email_never_shown_or_refused_is_not_confirmed():
    assert not email_was_confirmed("pera@test.local", [user("pera@test.local"), asst("Great.")])
    refused = [asst("Is pera@test.local correct?"), user("No, it is pero@test.local")]
    assert not email_was_confirmed("pera@test.local", refused)


def test_only_the_first_answer_after_the_readback_counts():
    # "da" kasnije u razgovoru ne potvrđuje email koji je odmah odbijen
    history = [asst("Is pera@test.local correct?"), user("No"), asst("Anything else?"), user("Yes")]
    assert not email_was_confirmed("pera@test.local", history)


def test_corrected_email_needs_its_own_readback():
    history = [
        asst("Is pera@test.local correct?"), user("No, pero@test.local"),
        asst("Is pero@test.local correct?"), user("Yes"),
    ]  # fmt: skip
    assert email_was_confirmed("pero@test.local", history)
    assert not email_was_confirmed("pera@test.local", history)


def test_nothing_to_confirm_when_email_is_empty():
    assert email_was_confirmed(None, [])
    assert email_was_confirmed("  ", [])


def test_tool_calls_between_readback_and_answer_are_skipped():
    history = [
        asst("Is pera@test.local correct?"),
        {"role": "tool", "tool_call_id": "x", "content": "{}"},
        user("Yes"),
    ]
    assert email_was_confirmed("pera@test.local", history)


# ---------- orchestrator ----------


def test_booking_goes_through_after_email_readback_and_two_yes(session_factory, world, db):  # noqa: F811
    service, barber = world
    llm = ScriptedLLM(
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=START),
        say("Your email is pera@test.local. Is that correct?"),
        say("Haircut Monday at 10:00 with Ana, 15 EUR. Do you confirm?"),
        call("confirm_booking", "c2", hold_id=1, customer_name="Pera", email="pera@test.local"),
        say("Done."),
    )
    agent = make_agent(session_factory, llm, verify_email=True)

    first = turn(agent, "Haircut Monday at 10, I am Pera, pera at test dot local")
    turn(agent, "Yes", conversation_id=first.conversation_id)
    last = turn(agent, "Yes", conversation_id=first.conversation_id)
    db.expire_all()

    assert [(e.name, e.is_error) for e in last.tool_events] == [("confirm_booking", False)]
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.confirmed


def test_email_never_read_back_blocks_the_booking(session_factory, world, db):  # noqa: F811
    service, barber = world
    llm = ScriptedLLM(
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=START),
        say("Haircut Monday at 10:00 with Ana, 15 EUR. Do you confirm?"),
        call("confirm_booking", "c2", hold_id=1, customer_name="Pera", email="pera@test.local"),
        say("Is pera@test.local correct?"),
    )
    agent = make_agent(session_factory, llm, verify_email=True)

    first = turn(agent, "Haircut Monday at 10, Pera, pera@test.local")
    second = turn(agent, "Yes", conversation_id=first.conversation_id)
    db.expire_all()

    assert "email_not_verified" in second.tool_events[0].result
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.held


def test_model_cannot_swap_in_a_different_email_after_readback(session_factory, world, db):  # noqa: F811
    service, barber = world
    llm = ScriptedLLM(
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=START),
        say("Your email is pera@test.local. Is that correct?"),
        say("Haircut Monday at 10:00 with Ana. Do you confirm?"),
        call("confirm_booking", "c2", hold_id=1, customer_name="Pera", email="pero@test.local"),
        say("Sorry."),
    )
    agent = make_agent(session_factory, llm, verify_email=True)

    first = turn(agent, "Haircut Monday at 10, Pera, pera at test dot local")
    turn(agent, "Yes", conversation_id=first.conversation_id)
    last = turn(agent, "Yes", conversation_id=first.conversation_id)
    db.expire_all()

    assert "email_not_verified" in last.tool_events[0].result
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.held


def test_text_chat_is_unchanged_without_verify_email(session_factory, world, db):  # noqa: F811
    service, barber = world
    llm = ScriptedLLM(
        call("hold_slot", service_id=service.id, barber_id=barber.id, start_at=START),
        say("Do you confirm?"),
        call("confirm_booking", "c2", hold_id=1, customer_name="Pera", email="pera@test.local"),
        say("Done."),
    )
    agent = make_agent(session_factory, llm)  # verify_email isključen

    first = turn(agent, "Haircut Monday at 10, Pera, pera@test.local")
    second = turn(agent, "Yes", conversation_id=first.conversation_id)
    db.expire_all()

    assert second.tool_events[0].is_error is False
    assert db.scalar(select(Appointment.status)) == AppointmentStatus.confirmed
