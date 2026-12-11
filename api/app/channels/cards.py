"""Kartice za chat UI izvedene iz rezultata alata (model ne piše JSON za interfejs).

Ostaje najviše jedna kartica po vrsti: lista slotova, potvrda, ishod (rezervisano/otkazano).
Kartica ishoda briše ranije kartice slotova i potvrde, a novi hold briše ranije slotove.
Dugmad za izbor usluge ili frizera postoje samo dok razgovor nije stigao do slotova.
"""

import json
from typing import Any

from app.agent.orchestrator import ToolEvent

OUTCOME_TOOLS = {"confirm_booking": "booked", "reschedule_booking": "booked", "cancel_booking": "cancelled"}
CATALOG_TOOLS = {"list_services": "services", "list_employees": "barbers"}  # alat -> vrsta kartice


def cards_from_events(events: list[ToolEvent]) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    catalog: dict[str, list] = {}
    for event in events:
        if event.is_error:
            continue
        try:
            data = json.loads(event.result)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue

        if kind := CATALOG_TOOLS.get(event.name):
            if data.get(kind):
                catalog[kind] = data[kind]
        elif event.name == "find_available_slots" and data.get("slots"):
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
    if not cards:
        # Frizeri se traže za izabranu uslugu, pa imaju prednost nad listom usluga.
        for kind in ("barbers", "services"):
            if kind in catalog:
                return [{"type": kind, kind: catalog[kind]}]
    return cards
