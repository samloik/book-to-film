"""Общие типы импорта книги: главы, метаданные, запись на диск."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from btf.slugs import slugify, unique

WORD_RE = re.compile(r"[\w'-]+", re.UNICODE)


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
    return chapters


def write_book(book: ImportedBook, out_dir: Path) -> dict[str, object]:
    """Пишет chapters/<id>.md и book.json. Возвращает содержимое book.json."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, object]] = []

    for chapter in book.chapters:
        path = out_dir / f"{chapter.id}.md"
        path.write_text(f"# {chapter.title}\n\n{chapter.text}\n", encoding="utf-8")
        written.append(
            {
                "id": chapter.id,
                "number": chapter.number,
                "title": chapter.title,
                "words": chapter.words,
                "file": f"{out_dir.name}/{path.name}",
            }
        )

    payload = {
        "title": book.meta.title,
        "author": book.meta.author,
        "language": book.meta.language,
        "source_format": book.meta.source_format,
        "source_file": book.meta.source_file,
        "chapters": written,
        "total_words": book.words,
    }
    (out_dir / "book.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return payload
