"""Detekcija potvrde i odbijanja u poruci mušterije (srpski/engleski).

Orchestrator ovo koristi kao ogradu: alat koji menja stanje (confirm/cancel/reschedule) se
izvršava samo ako poslednja poruka mušterije izričito pristaje i ne odbija. Namerno je stroga
na strani bezbednosti: poruka bez jasnog "da" (npr. samo ime i email) ili mešana poruka
("da, ali ne treba mi podsetnik") se odbija, pa model mora da pita ponovo.
"""

import re

from app.core.text import fold

_EMAIL_RE = re.compile(r"[^\s@,;:]+@[^\s@,;:]+")

# Počeci poruka koje šalju dugmad za izbor (rečnik `say` u web/lib/i18n.ts).
BUTTON_PREFIXES = (
    "Biram termin:", "Biram uslugu:", "Biram frizera:",
    "I choose slot:", "I choose service:", "I choose barber:",
)  # fmt: skip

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
    # Email adrese se izbacuju: "ne.maric@..." nije odbijanje, a "da@..." nije pristanak.
    folded = fold(_EMAIL_RE.sub(" ", text)).replace("'", "").replace("’", "")
    return folded, set(re.findall(r"[a-z0-9]+", folded))


def name_was_given(name: str, messages: list[str]) -> bool:
    """Da li se svaka reč imena pojavljuje u porukama mušterije (model ume da izmisli ime)."""
    said: set[str] = set()
    for text in messages:
        if not text.startswith(BUTTON_PREFIXES):  # dugmad mogu da sadrže ime frizera
            said |= _words(text)[1]
    return _words(name)[1] <= said


def email_was_confirmed(email: str | None, messages: list[dict]) -> bool:
    """Da li je mušterija potvrdila email (glasovni kanal, jer STT lako pogreši).

    Email je potvrđen kad ga je asistent ispisao u svojoj poruci, a PRVA sledeća poruka mušterije
    izričito pristaje. Ispravljen email ne prolazi dok ga asistent ponovo ne ispiše i dok mušterija
    ne pristane. `messages` je istorija pre trenutnog kruga.
    """
    wanted = (email or "").strip().casefold()
    if not wanted:
        return True  # nema šta da se potvrdi; sam alat odbija prazan email
    for i, message in enumerate(messages):
        content = message.get("content")
        if message.get("role") != "assistant" or not isinstance(content, str):
            continue
        if wanted not in content.casefold():
            continue
        answer = next((m for m in messages[i + 1 :] if m.get("role") == "user"), None)
        if answer and isinstance(answer.get("content"), str) and is_agreement(answer["content"]):
            return True
    return False


def is_decline(text: str) -> bool:
    folded, words = _words(text)
    return bool(words & _DECLINE_WORDS) or any(p in folded for p in _DECLINE_PHRASES)


def is_agreement(text: str) -> bool:
    """Izričito pristajanje bez ikakvog odbijanja u istoj poruci."""
    if is_decline(text):
        return False
    folded, words = _words(text)
    return bool(words & _AGREE_WORDS) or any(p in folded for p in _AGREE_PHRASES)
