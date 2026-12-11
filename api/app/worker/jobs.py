"""Jedan krug workera. Pravila su u `app/core`; ovde su samo redosled i transakcije."""

import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from app.core.availability import utc_now
from app.core.booking import expire_holds
from app.core.reminders import queue_due_reminders
from app.core.waitlist import expire_past_entries, offer_free_slots
from app.notifications import send_pending

log = logging.getLogger(__name__)


def run_once(factory: sessionmaker[Session], now: datetime | None = None) -> dict[str, int]:
    """Izvršava sve poslove, svaki u svojoj transakciji. Vraća broj obrađenih po poslu.

    Greška u jednom poslu se beleži i ne zaustavlja ostale.
    """
    at = now or utc_now()
    steps: tuple[tuple[str, Callable[[Session], int]], ...] = (
        ("holds", lambda s: expire_holds(s, at)),
        ("waitlist_expired", lambda s: expire_past_entries(s, at)),
        ("offers", lambda s: len(offer_free_slots(s, at))),
        ("reminders", lambda s: queue_due_reminders(s, at)),
        # Bez zadatog `now` outbox poredi u satu baze (vidi `send_pending`).
        ("sent", lambda s: send_pending(s, now)),
    )
    counts: dict[str, int] = {}
    for name, job in steps:
        try:
            with factory() as session:
                counts[name] = job(session)
                session.commit()
        except Exception:  # noqa: BLE001 - worker mora da preživi pad baze ili SMTP-a
            log.exception("Posao '%s' nije uspeo", name)
    return counts
