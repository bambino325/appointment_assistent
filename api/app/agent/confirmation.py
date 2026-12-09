"""Detekcija potvrde i odbijanja u poruci mušterije (srpski/engleski).

Orchestrator ovo koristi kao ogradu: alat koji menja stanje (confirm/cancel/reschedule) se
izvršava samo ako poslednja poruka mušterije izričito pristaje i ne odbija. Namerno je stroga
na strani bezbednosti: poruka bez jasnog "da" (npr. samo ime i email) ili mešana poruka
("da, ali ne treba mi podsetnik") se odbija, pa model mora da pita ponovo.
"""

import re

from app.core.text import fold

_DECLINE_WORDS = {
    "ne", "nemoj", "necu", "nikako", "odustajem", "odustani", "odustao", "odustala",
    "no", "nope", "nah", "stop", "dont", "nevermind",
}  # fmt: skip
_DECLINE_PHRASES = ("never mind", "do not", "not now", "changed my mind", "promenio sam", "predomislio")

_AGREE_WORDS = {
    "da", "yes", "yep", "yeah", "yup", "ok", "okay", "moze", "vazi", "potvrdjujem", "potvrdi",
    "potvrdjeno", "confirm", "confirmed", "sure", "naravno", "svakako", "super", "odlicno",
    "perfektno", "tacno", "slazem", "dogovoreno", "aha", "jeste", "ajde", "hajde", "correct",
    "fine", "agreed",
}  # fmt: skip
_AGREE_PHRASES = ("u redu", "go ahead", "book it", "sounds good", "do it", "that works", "zakazi")


def _words(text: str) -> tuple[str, set[str]]:
    folded = fold(text).replace("'", "").replace("’", "")
    return folded, set(re.findall(r"[a-z0-9]+", folded))


def is_decline(text: str) -> bool:
    folded, words = _words(text)
    return bool(words & _DECLINE_WORDS) or any(p in folded for p in _DECLINE_PHRASES)


def is_agreement(text: str) -> bool:
    """Izričito pristajanje bez ikakvog odbijanja u istoj poruci."""
    if is_decline(text):
        return False
    folded, words = _words(text)
    return bool(words & _AGREE_WORDS) or any(p in folded for p in _AGREE_PHRASES)
