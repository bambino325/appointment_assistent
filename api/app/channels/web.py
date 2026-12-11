"""Web chat kanal: jedan zahtev pokreće jedan krug razgovora sa agentom.

Sesija je nasumičan `session_id` koji generiše pregledač (nepogodiv, za razliku od rednog broja
razgovora). `POST /chat` vraća ceo odgovor kao JSON, a `POST /chat/stream` isti krug šalje
postepeno kao NDJSON (jedan događaj po liniji): `status`, `delta`, `reset`, pa `done` ili `error`.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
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
UNAVAILABLE = "Asistent trenutno nije dostupan. Pokušajte ponovo za nekoliko minuta."
_busy_sessions: set[str] = set()  # jedan krug po sesiji istovremeno
_running: set[asyncio.Task[None]] = set()  # referenca da task ne nestane pre kraja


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


def _claim_session(body: ChatIn, request: Request, limiter: RateLimiter) -> None:
    """Ograničenje učestalosti i zauzimanje sesije; pozivalac je posle kruga oslobađa."""
    client_ip = request.client.host if request.client else "unknown"
    if not (limiter.allow(f"ip:{client_ip}") and limiter.allow(f"session:{body.session_id}")):
        raise HTTPException(429, "Previše poruka u kratkom roku. Sačekajte trenutak.")
    if body.session_id in _busy_sessions:
        raise HTTPException(409, "Asistent još odgovara na prethodnu poruku.")
    _busy_sessions.add(body.session_id)


@router.post("/chat", response_model=ChatOut)
async def chat(
    body: ChatIn,
    request: Request,
    agent: Orchestrator = Depends(get_orchestrator),
    limiter: RateLimiter = Depends(get_chat_limiter),
) -> ChatOut:
    _claim_session(body, request, limiter)
    try:
        result = await agent.run_turn(body.message, channel="web", external_id=body.session_id)
    except LLMError as exc:
        log.warning("LLM nije dostupan: %s", exc)
        raise HTTPException(503, UNAVAILABLE) from exc
    finally:
        _busy_sessions.discard(body.session_id)
    return ChatOut(reply=result.reply, cards=cards_from_events(result.tool_events))


@router.post("/chat/stream")
async def chat_stream(
    body: ChatIn,
    request: Request,
    agent: Orchestrator = Depends(get_orchestrator),
    limiter: RateLimiter = Depends(get_chat_limiter),
) -> StreamingResponse:
    _claim_session(body, request, limiter)
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def work() -> None:
        try:
            result = await agent.run_turn(
                body.message, channel="web", external_id=body.session_id, on_event=queue.put_nowait
            )
            cards = cards_from_events(result.tool_events)
            queue.put_nowait({"type": "done", "reply": result.reply, "cards": cards})
        except LLMError as exc:
            log.warning("LLM nije dostupan: %s", exc)
            queue.put_nowait({"type": "error", "status": 503, "detail": UNAVAILABLE})
        except Exception:  # noqa: BLE001 - zaglavlja su već poslata, greška ide kao događaj
            log.exception("Krug razgovora nije uspeo")
            detail = "Došlo je do greške. Pokušajte ponovo."
            queue.put_nowait({"type": "error", "status": 500, "detail": detail})
        finally:
            _busy_sessions.discard(body.session_id)
            queue.put_nowait(None)

    # Zaseban task: ako mušterija zatvori stranicu, krug se ipak završi, pa u istoriji ne
    # ostane poziv alata bez rezultata.
    task = asyncio.create_task(work())
    _running.add(task)
    task.add_done_callback(_running.discard)

    async def lines() -> AsyncIterator[str]:
        while (event := await queue.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(
        lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"}
    )
