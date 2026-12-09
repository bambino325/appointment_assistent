"""Pomoćne funkcije za tekst mušterije: ćirilica u latinicu i svođenje na ASCII za poređenje."""

import unicodedata

_CYRILLIC = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ђ": "đ", "е": "e", "ж": "ž", "з": "z",
    "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m", "н": "n", "њ": "nj", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "ћ": "ć", "у": "u", "ф": "f", "х": "h", "ц": "c",
    "ч": "č", "џ": "dž", "ш": "š",
}  # fmt: skip
_TABLE = {ord(c): lat for c, lat in _CYRILLIC.items()}
_TABLE |= {ord(c.upper()): (lat[0].upper() + lat[1:]) for c, lat in _CYRILLIC.items()}


def cyrillic_to_latin(text: str) -> str:
    """Srpska ćirilica u latinicu (1:1). Ostali znakovi ostaju netaknuti."""
    return text.translate(_TABLE)


def fold(text: str) -> str:
    """Mala slova, latinica, bez dijakritika (đ -> dj): za poređenje reči, ne za prikaz."""
    text = cyrillic_to_latin(text).lower().replace("đ", "dj")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))
