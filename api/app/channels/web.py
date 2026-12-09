"""Web chat kanal: `POST /chat` pokreće jedan krug razgovora sa agentom.

Sesija je nasumičan `session_id` koji generiše pregledač (nepogodiv, za razliku od rednog broja
razgovora). Odgovor je običan JSON; streaming dolazi kasnije.
"""

import logging
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.agent.llm import LLMError, OpenAICompatClient
from app.agent.orchestrator import Orchestrator
from app.channels.cards import cards_from_events
from app.channels.ratelimit import RateLimiter
from app.config import get_settings
from app.db import get_session_factory
from app.mcp.server import create_server

log = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])

MAX_MESSAGE_CHARS = 1000
_busy_sessions: set[str] = set()  # jedan krug po sesiji istovremeno


class ChatIn(BaseModel):
    session_id: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    message: str = Field(max_length=MAX_MESSAGE_CHARS)

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Poruka ne sme biti prazna")
        return value


class ChatOut(BaseModel):
    reply: str
    cards: list[dict[str, Any]]


@lru_cache
def get_orchestrator() -> Orchestrator:
    return Orchestrator(OpenAICompatClient.from_settings(), create_server(), get_session_factory())


@lru_cache
def get_chat_limiter() -> RateLimiter:
    return RateLimiter(get_settings().chat_rate_per_minute)


async def close_orchestrator() -> None:
    if get_orchestrator.cache_info().currsize:
        await get_orchestrator().llm.aclose()  # type: ignore[attr-defined]
        get_orchestrator.cache_clear()


@router.post("/chat", response_model=ChatOut)
async def chat(
    body: ChatIn,
    request: Request,
    agent: Orchestrator = Depends(get_orchestrator),
    limiter: RateLimiter = Depends(get_chat_limiter),
) -> ChatOut:
    client_ip = request.client.host if request.client else "unknown"
    if not (limiter.allow(f"ip:{client_ip}") and limiter.allow(f"session:{body.session_id}")):
        raise HTTPException(429, "Previše poruka u kratkom roku. Sačekajte trenutak.")
    if body.session_id in _busy_sessions:
        raise HTTPException(409, "Asistent još odgovara na prethodnu poruku.")

    _busy_sessions.add(body.session_id)
    try:
        result = await agent.run_turn(body.message, channel="web", external_id=body.session_id)
    except LLMError as exc:
        log.warning("LLM nije dostupan: %s", exc)
        raise HTTPException(503, "Asistent trenutno nije dostupan. Pokušajte ponovo za nekoliko minuta.") from exc
    finally:
        _busy_sessions.discard(body.session_id)
    return ChatOut(reply=result.reply, cards=cards_from_events(result.tool_events))
