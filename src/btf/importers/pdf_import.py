"""PDF → главы. Границы глав: закладки PDF, иначе — крупные шрифты."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pymupdf

from btf.importers.base import (
    BookMeta,
    ImportedBook,
    ImportError_,
    apply_book_title,
    make_chapters,
)

MIN_TEXT_CHARS = 50  # меньше — считаем, что текстового слоя нет
SERVICE_PAGE_CHARS = 40  # страницы с таким объёмом — обложки и картинки, не текст
LATIN_SHARE = 0.5  # если латиницы больше половины букв — это реклама, а не проза
SERVICE_MARKERS = (
    "эта книга принадлежит",
    "книги в подарок",
    "под qr-кодом",
    "qr-код",
    "isbn",
    "удк",
    "ббк",
    "все права защищены",
    "литературно-художественное издание",
    "подписано в печать",
    "тираж",
    "заказ №",
)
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


JUNK_AUTHORS = {"head", "admin", "user", "unknown", "автор"}


def clean_title(raw: str | None, path: Path) -> str:
    """Название из метаданных, если оно не похоже на имя файла."""
    text = (raw or "").strip()
    looks_like_file = text.lower().endswith(".pdf") or bool(re.fullmatch(r"[\d\W]+", text or "x"))
    if text and not looks_like_file:
        return text

    stem = re.sub(r"^doc_[0-9a-f]+_", "", path.stem)
    stem = stem.replace("_", " ").strip()
    return " ".join(stem.split()) or path.stem


def clean_author(raw: str | None) -> str | None:
    text = (raw or "").strip()
    if not text or text.lower() in JUNK_AUTHORS or len(text) < 3:
        return None
    return text


def is_service_page(text: str) -> bool:
    """Служебная страница: обложка, титул, выходные данные, реклама, QR."""
    stripped = text.strip()
    if len(stripped) < SERVICE_PAGE_CHARS:
        return True
    lowered = stripped.lower()
    if any(marker in lowered for marker in SERVICE_MARKERS):
        return True

    letters = [char for char in stripped if char.isalpha()]
    if not letters:
        return True
    latin = sum(1 for char in letters if char.isascii())
    return latin / len(letters) > LATIN_SHARE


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


def _split_by_toc(
    pages: list[tuple[int, pymupdf.Page, str, bool]], doc: pymupdf.Document
) -> list[tuple[str, str]]:
    toc = [(title.strip(), page) for level, title, page in doc.get_toc(simple=True) if level == 1]
    toc = [(title, page) for title, page in toc if title]
    if not toc:
        return []

    by_number = {number: text for number, _page, text, service in pages if not service}
    blocks: list[tuple[str, str]] = []
    for index, (title, start) in enumerate(toc):
        end = toc[index + 1][1] if index + 1 < len(toc) else doc.page_count + 1
        span = range(max(start, 1), min(end, doc.page_count + 1))
        texts = [by_number[number] for number in span if number in by_number]
        text = "\n\n".join(texts)
        if text.strip():
            blocks.append((title, text))
    return blocks


def _split_by_font(pages: list[tuple[int, pymupdf.Page, str, bool]]) -> list[tuple[str, str]]:
    text_pages = [(page, text) for _number, page, text, service in pages if not service]
    if not text_pages:
        return []

    sizes: Counter[float] = Counter()
    for page, _text in text_pages:
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    content = span.get("text", "").strip()
                    if content:
                        sizes[round(float(span["size"]), 1)] += len(content)
    base = sizes.most_common(1)[0][0] if sizes else 0.0
    limit = base * HEADING_RATIO

    blocks: list[tuple[str, str]] = []
    title = ""
    chunks: list[str] = []
    for page, page_text in text_pages:
        headings = _heading_lines(page, limit) if base else []
        if headings:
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

        pages: list[tuple[int, pymupdf.Page, str, bool]] = []
        skipped: list[int] = []
        for number, page in enumerate(doc, start=1):
            text = _page_text(page)
            service = is_service_page(text)
            if service:
                skipped.append(number)
            pages.append((number, page, text, service))

        blocks = _split_by_toc(pages, doc) or _split_by_font(pages)
        if not blocks:
            raise ImportError_(f"в PDF {path.name} не нашлось текста по страницам")

        metadata = doc.metadata or {}
        lang = None
        meta = BookMeta(
            title=clean_title(metadata.get("title"), path),
            author=clean_author(metadata.get("author")),
            language=lang,
            source_format="pdf",
            source_file=str(path),
        )

    chapters = apply_book_title(make_chapters(blocks, fallback_prefix="glava"), meta.title)
    book = ImportedBook(meta=meta, chapters=chapters)
    book.skipped_pages = skipped
    return book
