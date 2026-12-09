"""Eval agenta na pravom modelu:

    uv run python -m evals.run --model qwen3.5:4b
    uv run python -m evals.run --model qwen3.5:4b --only book_combo,cancel_with_token --repeat 2

Za svaki scenario resetuje bazu `<ime>_eval`, seed-uje je, odigra skriptovan razgovor i
proveri stanje baze i pozvane alate. Rezultati se upisuju u evals/results/*.json.
"""

import argparse
import asyncio
import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from fastmcp import Client
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agent.llm import LLMError, OpenAICompatClient
from app.agent.orchestrator import Orchestrator
from app.config import get_settings
from app.mcp.server import create_server
from app.seed import seed
from app.testdb import ensure_database, truncate_all
from evals.scenarios import NOW, SCENARIOS, Scenario, Trace

RESULTS_DIR = Path(__file__).parent / "results"


async def create_existing_booking(server) -> dict[str, str]:
    """Rezervacija "Pera Perić", ponedeljak 10:00 kod Marka (ima token i referencu)."""
    async with Client(server) as client:
        hold = await client.call_tool(
            "hold_slot", {"service_id": 1, "barber_id": 1, "start_at": "2026-12-07T10:00"}
        )
        done = await client.call_tool(
            "confirm_booking",
            {
                "hold_id": hold.structured_content["hold_id"],
                "customer_name": "Pera Perić",
                "email": "pera@test.local",
            },
        )
    return {
        "ref": done.structured_content["booking"]["booking_reference"],
        "token": done.structured_content["management_token"],
    }


async def run_scenario(scenario: Scenario, llm: OpenAICompatClient, factory, engine) -> dict:
    truncate_all(engine)
    with factory() as session:
        seed(session)
        session.commit()
    server = create_server(factory, clock=lambda: NOW, send_notifications=False)
    variables: dict[str, str] = {}
    if scenario.existing_booking:
        variables = await create_existing_booking(server)

    agent = Orchestrator(llm, server, factory, clock=lambda: NOW)
    events, replies = [], []
    started = time.monotonic()
    error = None
    with factory() as db:
        trace = Trace(events, replies, db, variables)
        conversation_id = None
        try:
            for turn in scenario.turns:
                text = turn(trace) if callable(turn) else turn.format(**variables)
                result = await agent.run_turn(text, conversation_id)
                conversation_id = result.conversation_id
                events.extend(result.tool_events)
                replies.append(result.reply)
        except LLMError as exc:
            error = str(exc)
        failures = [f"LLM greška: {error}"] if error else scenario.check(trace)
    return {
        "name": scenario.name,
        "category": scenario.category,
        "passed": not failures,
        "failures": failures,
        "seconds": round(time.monotonic() - started, 1),
        "replies": replies,
        "tools": [
            {"name": e.name, "args": e.arguments, "error": e.is_error, "result": e.result[:300]} for e in events
        ],
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=get_settings().llm_model)
    parser.add_argument("--base-url", default=get_settings().llm_base_url)
    parser.add_argument("--only", help="imena scenarija odvojena zarezom")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()

    selected = [s for s in SCENARIOS if not args.only or s.name in args.only.split(",")]
    if not selected:
        raise SystemExit("Nijedan scenario ne odgovara filteru --only")

    url = ensure_database("eval")
    engine = create_engine(url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = get_settings()
    llm = OpenAICompatClient(
        args.base_url, args.model, settings.llm_api_key, settings.llm_temperature,
        settings.llm_reasoning_effort, timeout=900,
    )  # fmt: skip

    results = []
    try:
        for scenario in selected:
            for attempt in range(args.repeat):
                outcome = await run_scenario(scenario, llm, factory, engine)
                results.append(outcome)
                mark = "PASS" if outcome["passed"] else "FAIL"
                print(f"{mark} {scenario.name} ({outcome['seconds']}s)", flush=True)
                for reason in outcome["failures"]:
                    print(f"     - {reason}", flush=True)
    finally:
        await llm.aclose()
        engine.dispose()

    by_category = defaultdict(lambda: [0, 0])
    for r in results:
        by_category[r["category"]][0] += r["passed"]
        by_category[r["category"]][1] += 1
    passed = sum(r["passed"] for r in results)
    print(f"\n{args.model}: {passed}/{len(results)} prošlo")
    for category, (ok, total) in sorted(by_category.items()):
        print(f"  {category}: {ok}/{total}")

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{args.model.replace(':', '_').replace('/', '_')}-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps({"model": args.model, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Rezultati: {out}")


if __name__ == "__main__":
    asyncio.run(main())
