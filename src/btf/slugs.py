"""Слуги для id глав и файлов: кириллица → латиница, без пустых имён."""

from __future__ import annotations

import re

TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g",
}

SLUG_MAX = 60


def transliterate(text: str) -> str:
    lowered = text.lower()
    return "".join(TRANSLIT.get(char, char) for char in lowered)


def slugify(text: str, fallback: str = "glava") -> str:
    """'Глава 1. Дом у обрыва' → 'glava_1_dom_u_obryva'."""
    ascii_text = transliterate(text)
    ascii_text = re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")
    ascii_text = re.sub(r"_{2,}", "_", ascii_text)[:SLUG_MAX].strip("_")
    if not ascii_text or not re.match(r"^[a-z0-9]", ascii_text):
        return fallback
    if len(ascii_text) < 2:
        return f"{fallback}_{ascii_text}"
    return ascii_text


def unique(existing: set[str], candidate: str) -> str:
    """Одинаковые названия глав не должны затирать друг друга."""
    if candidate not in existing:
        return candidate
    index = 2
    while f"{candidate}_{index}" in existing:
        index += 1
    return f"{candidate}_{index}"
