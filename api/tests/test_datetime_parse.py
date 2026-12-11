from datetime import date, time

import pytest

from app.core.datetime_parse import resolve_datetime

TUESDAY = date(2026, 12, 8)


def parse(text: str, today: date = TUESDAY):
    r = resolve_datetime(text, today)
    return r.date_from, r.date_to, r.not_before, r.not_after


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("sutra posle 5", (date(2026, 12, 9), date(2026, 12, 9), time(17, 0), None)),
        ("Sutra posle 5h", (date(2026, 12, 9), date(2026, 12, 9), time(17, 0), None)),
        ("tomorrow after 5pm", (date(2026, 12, 9), date(2026, 12, 9), time(17, 0), None)),
        ("danas pre 11", (TUESDAY, TUESDAY, None, time(11, 0))),
        ("prekosutra u 10:30", (date(2026, 12, 10), date(2026, 12, 10), time(10, 30), time(10, 30))),
        ("u petak ujutru", (date(2026, 12, 11), date(2026, 12, 11), None, time(11, 45))),
        ("u petak popodne", (date(2026, 12, 11), date(2026, 12, 11), time(12, 0), time(16, 45))),
        ("next friday evening", (date(2026, 12, 11), date(2026, 12, 11), time(17, 0), None)),
        ("u utorak", (date(2026, 12, 15), date(2026, 12, 15), None, None)),  # danas je utorak
        ("u četvrtak od 9 do 12", (date(2026, 12, 10), date(2026, 12, 10), time(9, 0), time(12, 0))),
        ("2026-12-20", (date(2026, 12, 20), date(2026, 12, 20), None, None)),
        ("12. decembra u 3", (date(2026, 12, 12), date(2026, 12, 12), time(15, 0), time(15, 0))),
        ("december 12", (date(2026, 12, 12), date(2026, 12, 12), None, None)),
        ("15.12.", (date(2026, 12, 15), date(2026, 12, 15), None, None)),
        ("5.1.2027.", (date(2027, 1, 5), date(2027, 1, 5), None, None)),
        ("3. januara", (date(2027, 1, 3), date(2027, 1, 3), None, None)),  # prošao, pa sledeća godina
        ("ove nedelje", (TUESDAY, date(2026, 12, 13), None, None)),
        ("sledeće nedelje", (date(2026, 12, 14), date(2026, 12, 20), None, None)),
        ("u nedelju", (date(2026, 12, 13), date(2026, 12, 13), None, None)),
        ("sutra u 17h", (date(2026, 12, 9), date(2026, 12, 9), time(17, 0), time(17, 0))),
        ("sutra uveče", (date(2026, 12, 9), date(2026, 12, 9), time(17, 0), None)),
        ("saturday at 2pm", (date(2026, 12, 12), date(2026, 12, 12), time(14, 0), time(14, 0))),
        ("danas ili sutra", (TUESDAY, date(2026, 12, 9), None, None)),
        ("today or tomorrow after 3pm", (TUESDAY, date(2026, 12, 9), time(15, 0), None)),
        ("sutra i prekosutra ujutru", (date(2026, 12, 9), date(2026, 12, 10), None, time(11, 45))),
    ],
)
def test_resolves_phrases(text, expected):
    assert parse(text) == expected


def test_nothing_found_returns_empty():
    assert parse("hocu sisanje") == (None, None, None, None)
    assert resolve_datetime("hocu sisanje", TUESDAY).matched == []


def test_invalid_calendar_date_is_ignored():
    assert parse("31. februara")[:2] == (None, None)


def test_matched_lists_what_was_understood():
    assert resolve_datetime("sutra posle 5", TUESDAY).matched == ["sutra", "posle 5"]


def test_cyrillic_input_is_understood():
    assert parse("сутра после 5") == parse("sutra posle 5")
    assert parse("Сутра ујутру")[:2] == (date(2026, 12, 9), date(2026, 12, 9))
