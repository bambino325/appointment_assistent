"""Kartice za chat UI izvedene iz rezultata alata (model ne piše JSON za interfejs).

Ostaje najviše jedna kartica po vrsti: lista slotova, potvrda, ishod (rezervisano/otkazano).
Kartica ishoda briše ranije kartice slotova i potvrde, a novi hold briše ranije slotove.
"""

import json
from typing import Any

from app.agent.orchestrator import ToolEvent

OUTCOME_TOOLS = {"confirm_booking": "booked", "reschedule_booking": "booked", "cancel_booking": "cancelled"}


def cards_from_events(events: list[ToolEvent]) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for event in events:
        if event.is_error:
            continue
        try:
            data = json.loads(event.result)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue

        if event.name == "find_available_slots" and data.get("slots"):
            cards = [c for c in cards if c["type"] != "slots"]
            cards.append({"type": "slots", "slots": data["slots"]})
        elif event.name == "hold_slot":
            cards = [c for c in cards if c["type"] not in ("slots", "confirm")]
            cards.append(
                {"type": "confirm", "booking": data["booking"], "expires_at": data.get("expires_at")}
            )
        elif event.name in OUTCOME_TOOLS:
            cards = [c for c in cards if c["type"] not in ("slots", "confirm")]
            card: dict[str, Any] = {"type": OUTCOME_TOOLS[event.name], "booking": data["booking"]}
            if data.get("manage_url"):
                card["manage_url"] = data["manage_url"]
            cards.append(card)
    return cards
