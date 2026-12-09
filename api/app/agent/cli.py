"""Razgovor sa agentom u terminalu (lokalni model, razvojna baza):

    uv run python -m app.agent.cli            # interaktivno, kraj sa Ctrl+Z/Ctrl+D ili "exit"
    echo "koje usluge imate?" | uv run python -m app.agent.cli
"""

import asyncio
import sys

from app.agent.llm import LLMError, OpenAICompatClient
from app.agent.orchestrator import Orchestrator
from app.db import get_session_factory
from app.mcp.server import create_server


async def main() -> None:
    llm = OpenAICompatClient.from_settings()
    agent = Orchestrator(llm, create_server(), get_session_factory())
    print(f"Model: {llm.model} @ {llm.url}. Kucaj poruku (exit za kraj).", file=sys.stderr)
    conversation_id = None
    try:
        for line in sys.stdin:
            text = line.strip()
            if text.lower() in ("exit", "quit"):
                break
            if not text:
                continue
            try:
                result = await agent.run_turn(text, conversation_id)
            except LLMError as exc:
                print(f"[LLM greška] {exc}", file=sys.stderr)
                continue
            conversation_id = result.conversation_id
            for event in result.tool_events:
                marker = "!" if event.is_error else "-"
                print(f"  {marker} {event.name}({event.arguments}) -> {event.result[:160]}", file=sys.stderr)
            print(f"Agent: {result.reply}\n")
    finally:
        await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main())
