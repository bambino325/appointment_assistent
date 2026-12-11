"""Tumačenje izraza kao "sutra posle 5" ili "next friday morning" (srpski i engleski).

Deterministički, bez LLM-a: model samo prosledi tekst mušterije, a ovde se računa datum.
Vraća ono što je pronašao; šta nije pomenuto ostaje None, a agent tada pita mušteriju.
"""

import re
from dataclasses import dataclass, field
from datetime import date, time, timedelta

from app.core.text import fold

_WEEKDAYS = {
    "ponedeljak": 0, "ponedeljka": 0, "pon": 0, "monday": 0, "mon": 0,
    "utorak": 1, "utorka": 1, "uto": 1, "tuesday": 1, "tue": 1,
    "sreda": 2, "sredu": 2, "srede": 2, "sre": 2, "wednesday": 2, "wed": 2,
    "cetvrtak": 3, "cetvrtka": 3, "cet": 3, "thursday": 3, "thu": 3,
    "petak": 4, "petka": 4, "pet": 4, "friday": 4, "fri": 4,
    "subota": 5, "subotu": 5, "subote": 5, "sub": 5, "saturday": 5, "sat": 5,
    "nedelja": 6, "nedelju": 6, "ned": 6, "sunday": 6, "sun": 6,
}  # fmt: skip
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "maj": 5, "may": 5, "jun": 6, "jul": 7,
    "avg": 8, "aug": 8, "sep": 9, "okt": 10, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_NEAR_DAYS = {
    "danas": 0, "today": 0, "sutra": 1, "sjutra": 1, "tomorrow": 1, "prekosutra": 2,
}  # fmt: skip
_NEAR_DAY_RE = "|".join(_NEAR_DAYS)


@dataclass
class ResolvedWhen:
    date_from: date | None = None
    date_to: date | None = None
    not_before: time | None = None
    not_after: time | None = None
    matched: list[str] = field(default_factory=list)


def _normalize(text: str) -> str:
    return fold(text)  # uključuje ćirilicu


def _salon_hour(hour: int, suffix: str | None) -> int:
    """Salon radi 9-17: "5" bez oznake znači 17h, "9" znači 9h."""
    if suffix in ("pm", "popodne", "uvece", "veceras"):
        return hour + 12 if hour < 12 else hour
    if suffix in ("am", "ujutru", "prepodne"):
        return 0 if hour == 12 else hour
    return hour + 12 if 1 <= hour <= 8 else hour


_TIME = r"(\d{1,2})(?::(\d{2})|h(?=\W|$))?\s*(am|pm|popodne|ujutru|prepodne|uvece|h|casova|casa)?"
_BEFORE_WORDS = r"pre|prije|before|do|until|by"
_AFTER_WORDS = r"posle|poslije|nakon|after|od|from|since"
_AT_WORDS = r"u|at|oko|around"


def _parse_clock(hour_s: str, minute_s: str | None, suffix: str | None) -> time | None:
    hour = int(hour_s)
    minute = int(minute_s) if minute_s else 0
    if minute > 59 or hour > 24 or (hour == 0 and not minute_s):
        return None
    hour = _salon_hour(hour, suffix) if not minute_s or hour <= 12 else hour
    return time(hour % 24, minute) if hour < 24 else None


def resolve_datetime(text: str, today: date) -> ResolvedWhen:
    t = " " + _normalize(text) + " "
    result = ResolvedWhen()

    _resolve_date(t, today, result)
    _resolve_time(t, result)
    return result


def _resolve_date(t: str, today: date, out: ResolvedWhen) -> None:
    def single(day: date, label: str) -> None:
        out.date_from = out.date_to = day
        out.matched.append(label)

    if m := re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t):
        try:
            return single(date(int(m[1]), int(m[2]), int(m[3])), m[0])
        except ValueError:
            pass
    if m := re.search(rf"\b(\d{{1,2}})\.?\s*(?:-|/|\s)?\s*({_MONTH_RE})[a-z]*\b", t) or re.search(
        rf"\b({_MONTH_RE})[a-z]*\.?\s+(\d{{1,2}})\b", t
    ):
        day_s, mon_s = (m[1], m[2]) if m[1].isdigit() else (m[2], m[1])
        if (day := _build_date(today, int(day_s), _MONTHS[mon_s[:3]])) is not None:
            return single(day, m[0].strip())
    if m := re.search(r"\b(\d{1,2})\.\s*(\d{1,2})\.(?:\s*(\d{4}))?(?!\d)", t) or re.search(
        r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", t
    ):
        year = int(m[3]) if m[3] else None
        if (day := _build_date(today, int(m[1]), int(m[2]), year)) is not None:
            return single(day, m[0].strip())

    # "danas ili sutra" je raspon, a ne samo drugi dan.
    if m := re.search(rf"\b({_NEAR_DAY_RE})\s+(?:ili|i|or|and)\s+({_NEAR_DAY_RE})\b", t):
        first, last = sorted((_NEAR_DAYS[m[1]], _NEAR_DAYS[m[2]]))
        out.date_from = today + timedelta(days=first)
        out.date_to = today + timedelta(days=last)
        out.matched.append(m[0].strip())
        return

    if re.search(r"\b(prekosutra|day after tomorrow)\b", t):
        return single(today + timedelta(days=2), "prekosutra")
    if re.search(r"\b(sutra|sjutra|tomorrow|tmrw)\b", t):
        return single(today + timedelta(days=1), "sutra")
    if re.search(r"\b(danas|today|veceras|tonight)\b", t):
        return single(today, "danas")

    if m := re.search(r"\b(ove|ovu|this|sledece|sledecu|naredne|narednu|next)\s+(nedelj[ue]?|week)\b", t):
        monday = today - timedelta(days=today.weekday())
        if m[1] in ("this", "ove", "ovu"):
            out.date_from, out.date_to = today, monday + timedelta(days=6)
        else:
            out.date_from = monday + timedelta(days=7)
            out.date_to = monday + timedelta(days=13)
        out.matched.append(m[0].strip())
        return

    words = re.findall(r"[a-z]+", t)
    for word in words:
        if word in _WEEKDAYS and not _is_week_phrase(t, word):
            ahead = (_WEEKDAYS[word] - today.weekday()) % 7 or 7
            return single(today + timedelta(days=ahead), word)


def _is_week_phrase(t: str, word: str) -> bool:
    return word.startswith("ned") and bool(re.search(r"\b(ove|ovu|sledece|sledecu|naredne)\s+nedelj", t))


def _build_date(today: date, day: int, month: int, year: int | None = None) -> date | None:
    try:
        if year is not None:
            return date(year, month, day)
        candidate = date(today.year, month, day)
        return candidate if candidate >= today else date(today.year + 1, month, day)
    except ValueError:
        return None


def _resolve_time(t: str, out: ResolvedWhen) -> None:
    # Prvo delovi dana, jer "posle podne" ne sme da se tumači kao "posle <broj>".
    if re.search(r"\b(popodne|posle podne|afternoon)\b", t):
        out.not_before, out.not_after = time(12, 0), time(16, 45)
        out.matched.append("popodne")
    elif re.search(r"\b(ujutru|jutro|jutros|prepodne|pre podne|morning)\b", t):
        out.not_after = time(11, 45)
        out.matched.append("ujutru")
    elif re.search(r"\b(uvece|uvecer|veceras|evening)\b", t):
        out.not_before = time(17, 0)
        out.matched.append("uvece")

    if m := re.search(rf"\b({_AFTER_WORDS})\s+{_TIME}", t):
        if (clock := _parse_clock(m[2], m[3], m[4])) is not None:
            out.not_before = clock
            out.matched.append(m[0].strip())
    if m := re.search(rf"\b({_BEFORE_WORDS})\s+{_TIME}", t):
        if (clock := _parse_clock(m[2], m[3], m[4])) is not None:
            out.not_after = clock
            out.matched.append(m[0].strip())
    if out.not_before is None and out.not_after is None:
        # Tačno vreme: "u 5", "at 17:30", "u 10h". Datumi poput "u 12. decembar" ne spadaju ovde.
        m = re.search(rf"\b({_AT_WORDS})\s+{_TIME}(?!\s*\.?\s*(?:{_MONTH_RE}))", t)
        if m and (clock := _parse_clock(m[2], m[3], m[4])) is not None:
            out.not_before = out.not_after = clock
            out.matched.append(m[0].strip())
