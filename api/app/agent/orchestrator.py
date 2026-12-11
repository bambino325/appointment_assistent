"""Orchestrator: sopstveni tool loop između LLM-a i MCP servera.

Orchestrator je MCP klijent. Pravila koja ne smeju da zavise od modela (potvrda mušterije
pre rezervacije/otkazivanja) sprovode se ovde, ne u promptu.
"""

import json
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastmcp import Client, FastMCP
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.confirmation import email_was_confirmed, is_agreement, name_was_given
from app.agent.llm import LLMClient, LLMReply, ToolCall
from app.agent.prompt import build_system_prompt
from app.core.availability import utc_now
from app.core.settings_store import load_booking_settings
from app.core.text import cyrillic_to_latin
from app.models import Conversation, Message

log = logging.getLogger(__name__)

# Alat koji menja stanje sme da se pozove tek ako je u PRETHODNOM krugu razgovora uspešno
# pozvan alat sa leve strane, tj. mušterija je videla detalje i imala priliku da odgovori.
REQUIRES_EARLIER_TURN = {
    "confirm_booking": "hold_slot",
    "cancel_booking": "get_booking",
    "reschedule_booking": "get_booking",
}
NEEDS_CONFIRMATION_ERROR = (
    "ERROR [needs_user_confirmation] Show the customer the details first and ask them to "
    "confirm. Call {tool} only after the customer answers yes in a later message."
)
NOT_CONFIRMED_ERROR = (
    "ERROR [not_confirmed] The customer's last message is not an explicit yes (it is a refusal, "
    "or only new details), so {tool} was NOT run. Do not call it again in this reply. Show the customer "
    "the full details and ask: do you confirm? When they answer yes in their next message, "
    "call {tool} then."
)
# Alati koji upisuju ime mušterije: ime mora da potiče od nje, ne od modela.
TAKES_CUSTOMER_NAME = {"confirm_booking", "join_waitlist"}
NAME_NOT_GIVEN_ERROR = (
    "ERROR [name_not_given] The customer never told you the name '{name}', so {tool} was NOT run. "
    "Never use a barber's name or a guess. Ask the customer for their own name."
)
# Glasovni kanal: email koji je STT čuo mora da se ispiše i da ga mušterija potvrdi.
EMAIL_NOT_VERIFIED_ERROR = (
    "ERROR [email_not_verified] The customer has not confirmed their email: {value}. {tool} was NOT run. "
    "Write it exactly as text in your reply, ask 'Is that correct?', and call {tool} again only after "
    "the customer answers yes in a later message. If they correct it, repeat this with the new value."
)
FALLBACK_REPLY ="Izvinite, došlo je do greške. Možete li da ponovite? / Sorry, something went wrong. Could you repeat that?"
MAX_TOOL_RESULT_CHARS = 6000

# Događaji tokom kruga, za kanale koji prikazuju napredak: {"type": "delta", "text"},
# {"type": "status", "tool"} i {"type": "reset"} (do tada primljen tekst nije odgovor).
EventCallback = Callable[[dict[str, Any]], None]


@dataclass
class ToolEvent:
    name: str
    arguments: dict[str, Any]
    result: str
    is_error: bool


@dataclass
class TurnResult:
    conversation_id: int
    reply: str
    tool_events: list[ToolEvent] = field(default_factory=list)


class Orchestrator:
    def __init__(
        self,
        llm: LLMClient,
        mcp: FastMCP | str,
        session_factory: sessionmaker[Session],
        clock: Callable[[], datetime] = utc_now,
        max_steps: int = 8,
        history_limit: int = 40,
        verify_email: bool = False,
    ) -> None:
        self.llm = llm
        self.mcp = mcp  # FastMCP instanca (u procesu) ili URL udaljenog MCP servera
        self.session_factory = session_factory
        self.clock = clock
        self.max_steps = max_steps
        self.history_limit = history_limit
        self.verify_email = verify_email  # uključuje ga glasovni kanal

    async def run_turn(
        self,
        user_text: str,
        conversation_id: int | None = None,
        channel: str = "web",
        external_id: str | None = None,
        on_event: EventCallback | None = None,
    ) -> TurnResult:
        conversation_id, history = self._open_conversation(conversation_id, channel, external_id)
        # Ćirilica se odmah prevodi u latinicu: model, parser datuma i baza vide samo latinicu.
        user_message = {"role": "user", "content": cyrillic_to_latin(user_text)}
        self._save(conversation_id, user_message)

        full = [*history, user_message]
        turn_start = len(full) - 1  # indeks poruke mušterije u ovom krugu
        events: list[ToolEvent] = []

        async with Client(self.mcp) as client:
            tools = [_to_openai_tool(t) for t in await client.list_tools()]
            for _ in range(self.max_steps):
                context = [{"role": "system", "content": self._system_prompt()}]
                context += self._trim(full)
                reply, streamed = await self._ask(context, tools, on_event)

                assistant = _assistant_message(reply)
                self._save(conversation_id, assistant)
                full.append(assistant)
                if not reply.tool_calls:
                    text = cyrillic_to_latin(reply.content) if reply.content else FALLBACK_REPLY
                    return TurnResult(conversation_id, text, events)

                if on_event and streamed:
                    on_event({"type": "reset"})
                for call in reply.tool_calls:
                    if on_event:
                        on_event({"type": "status", "tool": call.name})
                    event = await self._execute(client, call, full, turn_start)
                    events.append(event)
                    tool_message = {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": event.result[:MAX_TOOL_RESULT_CHARS],
                    }
                    self._save(conversation_id, tool_message)
                    full.append(tool_message)

        log.warning("Dostignut limit od %s koraka u razgovoru %s", self.max_steps, conversation_id)
        return TurnResult(conversation_id, FALLBACK_REPLY, events)

    async def _ask(
        self,
        context: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_event: EventCallback | None,
    ) -> tuple[LLMReply, bool]:
        """Jedan poziv modela; drugi element kaže da li je deo teksta već prosleđen kanalu."""
        if on_event is None:
            return await self.llm.chat(context, tools), False
        sent: list[str] = []

        def forward(delta: str) -> None:
            sent.append(delta)
            on_event({"type": "delta", "text": cyrillic_to_latin(delta)})

        reply = await self.llm.chat(context, tools, on_text=forward)
        return reply, bool(sent)

    # ---------- alati ----------

    async def _execute(
        self, client: Client, call: ToolCall, full: list[dict[str, Any]], turn_start: int
    ) -> ToolEvent:
        try:
            arguments = json.loads(call.arguments or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("arguments must be a JSON object")
        except ValueError as exc:
            return ToolEvent(call.name, {}, f"ERROR Invalid JSON arguments: {exc}", True)

        prerequisite = REQUIRES_EARLIER_TURN.get(call.name)
        if prerequisite:
            if not _succeeded_before(full[:turn_start], prerequisite):
                return ToolEvent(call.name, arguments, NEEDS_CONFIRMATION_ERROR.format(tool=call.name), True)
            if not is_agreement(full[turn_start]["content"]):
                return ToolEvent(call.name, arguments, NOT_CONFIRMED_ERROR.format(tool=call.name), True)

        name = arguments.get("customer_name")
        if call.name in TAKES_CUSTOMER_NAME and isinstance(name, str):
            said = [m["content"] for m in full if m["role"] == "user"]
            if not name_was_given(name, said):
                error = NAME_NOT_GIVEN_ERROR.format(name=name, tool=call.name)
                return ToolEvent(call.name, arguments, error, True)

        if self.verify_email and call.name in TAKES_CUSTOMER_NAME:
            email = arguments.get("email")
            if isinstance(email, str) and not email_was_confirmed(email, full[:turn_start]):
                error = EMAIL_NOT_VERIFIED_ERROR.format(value=email, tool=call.name)
                return ToolEvent(call.name, arguments, error, True)

        try:
            result = await client.call_tool(call.name, arguments, raise_on_error=False)
        except Exception as exc:  # noqa: BLE001 - npr. nepoznat alat; model treba da vidi poruku
            return ToolEvent(call.name, arguments, f"ERROR {exc}", True)
        if result.is_error:
            text = result.content[0].text if result.content else "tool failed"
            return ToolEvent(call.name, arguments, f"ERROR {text}", True)
        payload = result.structured_content
        text = json.dumps(payload if payload is not None else result.data, ensure_ascii=False, default=str)
        return ToolEvent(call.name, arguments, text, False)

    # ---------- istorija ----------

    def _system_prompt(self) -> str:
        with self.session_factory() as session:
            tz = load_booking_settings(session).tz
        return build_system_prompt(self.clock().astimezone(tz))

    def _open_conversation(
        self, conversation_id: int | None, channel: str, external_id: str | None
    ) -> tuple[int, list[dict[str, Any]]]:
        with self.session_factory() as session:
            conversation = session.get(Conversation, conversation_id) if conversation_id else None
            if conversation is None and external_id:
                conversation = session.scalar(
                    select(Conversation).where(
                        Conversation.channel == channel, Conversation.external_id == external_id
                    )
                )
            if conversation is None:
                conversation = Conversation(channel=channel, external_id=external_id or _random_id())
                session.add(conversation)
                session.flush()
            history = [
                row.content
                for row in session.scalars(
                    select(Message).where(Message.conversation_id == conversation.id).order_by(Message.id)
                )
            ]
            session.commit()
            return conversation.id, history

    def _save(self, conversation_id: int, message: dict[str, Any]) -> None:
        with self.session_factory() as session:
            session.add(Message(conversation_id=conversation_id, role=message["role"], content=message))
            session.commit()

    def _trim(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Poslednjih N poruka, ali nikad ne počinje usred alat-poziva (mora od poruke mušterije)."""
        trimmed = messages[-self.history_limit :]
        while trimmed and trimmed[0]["role"] != "user":
            trimmed = trimmed[1:]
        return trimmed


def _assistant_message(reply: LLMReply) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": reply.content or ""}
    if reply.tool_calls:
        message["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
            for c in reply.tool_calls
        ]
    return message


def _succeeded_before(messages: list[dict[str, Any]], tool_name: str) -> bool:
    called: set[str] = set()
    for message in messages:
        for call in message.get("tool_calls") or []:
            if call["function"]["name"] == tool_name:
                called.add(call["id"])
        if (
            message["role"] == "tool"
            and message.get("tool_call_id") in called
            and not message["content"].startswith("ERROR")
        ):
            return True
    return False


def _to_openai_tool(tool: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": _strip_schema(tool.input_schema),
        },
    }


def _strip_schema(schema: Any) -> Any:
    """Izbaci šum (title, additionalProperties) da prompt ostane kratak za male modele."""
    if isinstance(schema, dict):
        return {
            k: _strip_schema(v)
            for k, v in schema.items()
            if k not in ("title", "additionalProperties")
        }
    if isinstance(schema, list):
        return [_strip_schema(v) for v in schema]
    return schema


def _random_id() -> str:
    return secrets.token_hex(8)
