"""PDF → главы. Границы глав: закладки PDF, иначе — крупные шрифты."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pymupdf

from btf.importers.base import BookMeta, ImportedBook, ImportError_, make_chapters

MIN_TEXT_CHARS = 50  # меньше — считаем, что текстового слоя нет
HEADING_RATIO = 1.25  # заголовок заметно крупнее основного текста
HEADING_MAX_CHARS = 120


def _median_size(doc: pymupdf.Document) -> float:
    sizes: Counter[float] = Counter()
    for page in doc:
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = span.get("text", "").strip()
                    if text:
                        sizes[round(float(span["size"]), 1)] += len(text)
    if not sizes:
        return 0.0
    return sizes.most_common(1)[0][0]


def _page_text(page: pymupdf.Page) -> str:
    blocks = [block[4].strip() for block in page.get_text("blocks")]
    return "\n\n".join(block for block in blocks if block)


def _heading_lines(page: pymupdf.Page, limit: float) -> list[str]:
    found: list[str] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [span for span in line.get("spans", []) if span.get("text", "").strip()]
            if not spans:
                continue
            text = " ".join(span["text"].strip() for span in spans)
            size = max(float(span["size"]) for span in spans)
            if size >= limit and len(text) <= HEADING_MAX_CHARS:
                found.append(text)
    return found


def _split_by_toc(doc: pymupdf.Document) -> list[tuple[str, str]]:
    toc = [(title.strip(), page) for level, title, page in doc.get_toc(simple=True) if level == 1]
    toc = [(title, page) for title, page in toc if title]
    if not toc:
        return []

    blocks: list[tuple[str, str]] = []
    for index, (title, start) in enumerate(toc):
        end = toc[index + 1][1] if index + 1 < len(toc) else doc.page_count + 1
        pages = range(max(start, 1), min(end, doc.page_count + 1))
        text = "\n\n".join(_page_text(doc[page - 1]) for page in pages)
        if text.strip():
            blocks.append((title, text))
    return blocks


def _split_by_font(doc: pymupdf.Document) -> list[tuple[str, str]]:
    base = _median_size(doc)
    limit = base * HEADING_RATIO
    blocks: list[tuple[str, str]] = []
    title = ""
    chunks: list[str] = []

    for page in doc:
        headings = _heading_lines(page, limit) if base else []
        page_text = _page_text(page)
        if headings and base:
            for heading in headings:
                page_text = page_text.replace(heading, "", 1)
            if chunks:
                blocks.append((title, "\n\n".join(chunks)))
            title = headings[0]
            chunks = [page_text]
        else:
            chunks.append(page_text)

    if chunks:
        blocks.append((title, "\n\n".join(chunks)))
    return [(t, c) for t, c in blocks if c.strip()]


def import_pdf(path: Path) -> ImportedBook:
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:  # pymupdf бросает свои типы на битых файлах
        raise ImportError_(f"не удалось открыть PDF {path.name}: {exc}") from exc

    with doc:
        total_chars = sum(len(page.get_text("text")) for page in doc)
        if total_chars < MIN_TEXT_CHARS:
            raise ImportError_(
                f"в PDF {path.name} нет текстового слоя — это скан. "
                "Нужен OCR (tesseract), иначе главы получатся пустыми."
            )

        blocks = _split_by_toc(doc) or _split_by_font(doc)
        if not blocks:
            raise ImportError_(f"в PDF {path.name} не нашлось текста по страницам")

        metadata = doc.metadata or {}
        lang = None
        meta = BookMeta(
            title=(metadata.get("title") or "").strip() or path.stem,
            author=(metadata.get("author") or "").strip() or None,
            language=lang,
            source_format="pdf",
            source_file=str(path),
        )

    return ImportedBook(meta=meta, chapters=make_chapters(blocks, fallback_prefix="glava"))
