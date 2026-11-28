"""DOCX → главы. Границы глав: стили заголовков и «Глава N» в начале абзаца."""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.document import Document as DocumentType
from docx.text.paragraph import Paragraph

from btf.importers.base import BookMeta, ImportedBook, ImportError_, make_chapters

HEADING_STYLES = ("heading", "заголовок", "title", "название")
NUMERIC_HEADING = re.compile(r"^(глава|часть|chapter|part)\s+[\dIVXLC]+", re.IGNORECASE)


def _style_name(paragraph: Paragraph) -> str:
    style = getattr(paragraph, "style", None)
    name = getattr(style, "name", "") or ""
    return name.lower()


def _is_heading(paragraph: Paragraph) -> bool:
    text = paragraph.text.strip()
    if not text or len(text) > 120:
        return False
    if any(marker in _style_name(paragraph) for marker in HEADING_STYLES):
        return True
    # «Глава 1» / «Часть II» без стилей — частая рукопись
    return bool(NUMERIC_HEADING.match(text)) and len(text.split()) <= 6


def import_docx(path: Path) -> ImportedBook:
    try:
        document: DocumentType = Document(str(path))
    except Exception as exc:  # python-docx бросает разные ошибки на битых файлах
        raise ImportError_(f"не удалось открыть DOCX {path.name}: {exc}") from exc

    blocks: list[tuple[str, str]] = []
    title = ""
    chunks: list[str] = []

    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        if _is_heading(paragraph):
            if chunks:
                blocks.append((title, "\n\n".join(chunks)))
            title = text
            chunks = []
        else:
            chunks.append(text)

    if chunks:
        blocks.append((title, "\n\n".join(chunks)))

    blocks = [(t, c) for t, c in blocks if c.strip()]
    if not blocks:
        raise ImportError_(f"в DOCX {path.name} не нашлось текста")

    props = document.core_properties
    meta = BookMeta(
        title=(props.title or "").strip() or path.stem,
        author=(props.author or "").strip() or None,
        language=(props.language or "").strip() or None,
        source_format="docx",
        source_file=str(path),
    )
    return ImportedBook(meta=meta, chapters=make_chapters(blocks, fallback_prefix="glava"))
