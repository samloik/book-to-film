"""Общие типы импорта книги: главы, метаданные, запись на диск."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from btf.normalize import (
    cyrillic_ratio,
    find_repeated_lines,
    looks_broken,
    normalize_text,
    strip_leading_title,
    word_delta,
)
from btf.slugs import slugify, unique

WORD_RE = re.compile(r"[\w'-]+", re.UNICODE)
MERGE_MIN_WORDS = 200  # фрагмент короче и с обрывком заголовка — это продолжение
WEAK_TITLE_CHARS = 12  # заголовок короче — считаем обрывком, а не названием
ARTIFICIAL_TITLE = re.compile(r"^(глава|часть|chapter|part)\s+\d+$", re.IGNORECASE)


@dataclass
class Chapter:
    """Одна глава книги в том виде, в каком её получил импортёр."""

    id: str
    number: int
    title: str
    text: str

    @property
    def words(self) -> int:
        return len(WORD_RE.findall(self.text))


@dataclass
class BookMeta:
    title: str
    author: str | None = None
    language: str | None = None
    source_format: str = ""
    source_file: str = ""


@dataclass
class ImportedBook:
    meta: BookMeta
    chapters: list[Chapter] = field(default_factory=list)
    skipped_pages: list[int] = field(default_factory=list)

    @property
    def words(self) -> int:
        return sum(chapter.words for chapter in self.chapters)


class ImportError_(RuntimeError):
    """Импорт невозможен: битый файл или неподдерживаемый формат."""


class UnsupportedFormat(ImportError_):
    """Расширение не из списка поддерживаемых."""


def make_chapters(blocks: list[tuple[str, str]], fallback_prefix: str = "glava") -> list[Chapter]:
    """(title, text) → главы с уникальными слугами и сквозной нумерацией."""
    used: set[str] = set()
    chapters: list[Chapter] = []
    for index, (title, text) in enumerate(blocks, start=1):
        clean_title = " ".join(title.split()) or f"Глава {index}"
        candidate = slugify(clean_title, fallback=f"{fallback_prefix}_{index}")
        candidate = unique(used, candidate)
        used.add(candidate)
        chapters.append(
            Chapter(
                id=candidate,
                number=index,
                title=clean_title,
                text=text.strip(),
            )
        )
    return merge_short_chapters(chapters)


def is_weak_title(title: str) -> bool:
    """Обрывок заголовка: одно слово, короче 20 знаков или «Глава 3»."""
    clean = " ".join(title.split())
    return (
        len(clean) < WEAK_TITLE_CHARS
        or len(clean.split()) <= 1
        or bool(ARTIFICIAL_TITLE.match(clean))
    )


def merge_short_chapters(chapters: list[Chapter]) -> list[Chapter]:
    """Короткий фрагмент без настоящего заголовка — это продолжение предыдущей главы."""
    merged: list[Chapter] = []
    for chapter in chapters:
        if merged and chapter.words < MERGE_MIN_WORDS and is_weak_title(chapter.title):
            previous = merged[-1]
            previous.text = f"{previous.text}\n\n{chapter.text}".strip()
            continue
        merged.append(chapter)

    for number, chapter in enumerate(merged, start=1):
        chapter.number = number
    return merged


def apply_book_title(chapters: list[Chapter], book_title: str) -> list[Chapter]:
    """Обрывки и «Глава 1» вместо названий заменяются на название книги."""
    clean = " ".join((book_title or "").split())
    if not clean:
        return chapters

    if len(chapters) == 1 and is_weak_title(chapters[0].title):
        chapters[0].title = clean
        chapters[0].id = slugify(clean, fallback="glava_1")
        return chapters

    artificial = [c for c in chapters if ARTIFICIAL_TITLE.match(" ".join(c.title.split()))]
    for chapter in artificial:
        chapter.title = f"{clean}, часть {chapter.number}"
        chapter.id = slugify(chapter.title, fallback=f"glava_{chapter.number}")
    return chapters


def write_book(book: ImportedBook, out_dir: Path, normalize: bool = True) -> dict[str, object]:
    """Пишет chapters/<id>.md и book.json. Возвращает содержимое book.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, object]] = []
    warnings: list[str] = []

    if getattr(book, "skipped_pages", None):
        warnings.append(
            f"пропущено служебных страниц: {len(book.skipped_pages)} "
            f"({', '.join(str(n) for n in book.skipped_pages[:10])}"
            f"{'…' if len(book.skipped_pages) > 10 else ''})"
        )

    repeated: set[str] = set()
    if normalize:
        repeated = find_repeated_lines(chapter.text for chapter in book.chapters)
        if repeated:
            warnings.append(
                f"удалены повторяющиеся строки (колонтитулы): {len(repeated)} шт."
            )

    raw_total = sum(chapter.words for chapter in book.chapters)

    for chapter in book.chapters:
        raw_words = chapter.words
        if normalize:
            text = strip_leading_title(chapter.text, chapter.title)
            chapter.text = normalize_text(text, repeated)
        clean_words = chapter.words
        delta = word_delta(raw_words, clean_words)
        if abs(delta) > 1.0 and raw_words >= 200:
            warnings.append(
                f"глава «{chapter.title}»: слов {raw_words} → {clean_words} ({delta:+.2f} %), "
                "потеря больше 1 % — проверь файл"
            )
        if looks_broken(chapter.text):
            warnings.append(
                f"глава «{chapter.title}»: текст похож на битую кодировку "
                f"(кириллицы {cyrillic_ratio(chapter.text):.0%})"
            )

        path = out_dir / f"{chapter.id}.md"
        path.write_text(f"# {chapter.title}\n\n{chapter.text}\n", encoding="utf-8")
        written.append(
            {
                "id": chapter.id,
                "number": chapter.number,
                "title": chapter.title,
                "words_raw": raw_words,
                "words": clean_words,
                "word_delta_pct": delta,
                "file": f"{out_dir.name}/{path.name}",
            }
        )

    total = sum(chapter.words for chapter in book.chapters)
    payload = {
        "title": book.meta.title,
        "author": book.meta.author,
        "language": book.meta.language,
        "source_format": book.meta.source_format,
        "source_file": book.meta.source_file,
        "normalized": normalize,
        "chapters": written,
        "total_words_raw": raw_total,
        "total_words": total,
        "word_delta_pct": word_delta(raw_total, total),
        "warnings": warnings,
    }
    (out_dir / "book.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return payload
