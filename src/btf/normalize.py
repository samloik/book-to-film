"""Нормализация текста главы: переносы, мусор, абзацы, проверки.

Правило: нормализация не должна менять смысл. Потеря слов больше 1 % —
сигнал ошибки, а не «ну почти».
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable

WORD_RE = re.compile(r"[\w'-]+", re.UNICODE)
CYRILLIC_RE = re.compile(r"[а-яё]", re.IGNORECASE)
LATIN_RE = re.compile(r"[a-z]", re.IGNORECASE)

HYPHEN_LINEBREAK = re.compile(r"(?<=\w)[ \t]*-[ \t]*\n+[ \t]*(?=\w)")
SINGLE_LINEBREAK = re.compile(r"(?<!\n)\n(?!\n)")
PAGE_NUMBER = re.compile(r"^\s*[-–—]?\s*\d{1,4}\s*[-–—]?\s*$")
MULTISPACE = re.compile(r"[ \t]{2,}")
BLANK_LINES = re.compile(r"\n{3,}")

INVISIBLE = {
    "\u00ad": "",  # мягкий перенос
    "\u200b": "",  # нулевой пробел
    "\u200c": "",
    "\u200d": "",
    "\ufeff": "",  # BOM
    "\u00a0": " ",  # неразрывный пробел
    "\u202f": " ",
    "\u2009": " ",
}
REPLACEMENT = "\ufffd"


def words(text: str) -> int:
    return len(WORD_RE.findall(text))


def dehyphenate(text: str) -> str:
    """'сло-\\nво' → 'слово': перенос внутри слова, а не дефис в составном."""
    return HYPHEN_LINEBREAK.sub("", text)


def clean_invisible(text: str) -> str:
    for char, replacement in INVISIBLE.items():
        text = text.replace(char, replacement)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def drop_page_numbers(text: str) -> str:
    lines = [line for line in text.split("\n") if not PAGE_NUMBER.match(line)]
    return "\n".join(lines)


def find_repeated_lines(texts: Iterable[str], min_share: float = 0.6) -> set[str]:
    """Повторяющиеся короткие строки в разных главах — это колонтитулы.

    На одной-двух главах статистики нет: одинаковые короткие строки там скорее
    часть текста, чем колонтитул, поэтому возвращаем пустое множество.
    """
    texts = list(texts)
    if len(texts) < 3:
        return set()
    seen: dict[str, set[int]] = defaultdict(set)
    for index, text in enumerate(texts):
        for line in {line.strip() for line in text.split("\n") if line.strip()}:
            if len(line) <= 80:
                seen[line].add(index)
    need = math.ceil(min_share * len(texts))
    return {line for line, chapters in seen.items() if len(chapters) >= need and len(line) > 1}


def drop_lines(text: str, lines: set[str]) -> str:
    if not lines:
        return text
    kept = [line for line in text.split("\n") if line.strip() not in lines]
    return "\n".join(kept)


def to_paragraphs(text: str) -> str:
    """Одиночный перевод строки — это перенос внутри абзаца, двойной — граница."""
    text = SINGLE_LINEBREAK.sub(" ", text)
    text = MULTISPACE.sub(" ", text)
    text = BLANK_LINES.sub("\n\n", text)
    return "\n\n".join(part.strip() for part in text.split("\n\n") if part.strip())


def strip_leading_title(text: str, title: str) -> str:
    """Заголовок главы часто дублируется первой строкой текста — убираем дубль."""
    cleaned = text.lstrip()
    head, _, rest = cleaned.partition("\n")
    if head.strip().casefold() == title.strip().casefold():
        return rest.lstrip("\n")
    return text


def normalize_text(text: str, repeated: set[str] | None = None) -> str:
    """Полный проход: невидимые символы → переносы → колонтитулы → абзацы."""
    text = clean_invisible(text)
    text = dehyphenate(text)
    text = drop_page_numbers(text)
    text = drop_lines(text, repeated or set())
    return to_paragraphs(text)


def cyrillic_ratio(text: str) -> float:
    """Доля кириллицы среди букв: ловит кракозябры и битую кодировку."""
    letters = len(CYRILLIC_RE.findall(text)) + len(LATIN_RE.findall(text))
    if not letters:
        return 0.0
    return len(CYRILLIC_RE.findall(text)) / letters


def looks_broken(text: str, min_ratio: float = 0.5) -> bool:
    if REPLACEMENT in text:
        return True
    return cyrillic_ratio(text) < min_ratio


def word_delta(before: int, after: int) -> float:
    """Относительное изменение числа слов в процентах."""
    if before == 0:
        return 0.0
    return round((after - before) * 100.0 / before, 3)
