"""EPUB → главы. Оглавление задаёт названия и границы глав."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import ebooklib
from ebooklib import epub
from lxml import html as lxml_html

from btf.importers.base import BookMeta, Chapter, ImportedBook, ImportError_, make_chapters

BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "div"}
NAV_NAMES = {"nav.xhtml", "toc.xhtml", "toc.ncx", "cover.xhtml", "titlepage.xhtml"}


def _first_meta(book: epub.EpubBook, namespace: str, name: str) -> str | None:
    values = book.get_metadata(namespace, name)
    if not values:
        return None
    value = values[0][0]
    return str(value).strip() or None


def _toc_titles(book: epub.EpubBook) -> dict[str, str]:
    """href → заголовок из оглавления (включая вложенные уровни)."""
    titles: dict[str, str] = {}

    def walk(nodes: Any) -> None:
        for node in nodes or []:
            if isinstance(node, (tuple, list)):
                walk(node)
                continue
            href = getattr(node, "href", None) or getattr(node, "file_name", None)
            title = getattr(node, "title", None)
            if href:
                titles[href.split("#")[0]] = (title or "").strip()
            children = getattr(node, "subitems", None)
            if children:
                walk(children)

    walk(book.toc)
    return titles


def _text_of(raw: bytes) -> str:
    """Текст документа: абзацы через пустую строку, без служебной разметки."""
    tree = lxml_html.fromstring(raw)
    for bad in tree.xpath("//script | //style | //nav"):
        bad.getparent().remove(bad)
    for bad in tree.xpath("//*[@epub:type='toc']", namespaces={"epub": "http://www.idpf.org/2007/ops"}):
        parent = bad.getparent()
        if parent is not None:
            parent.remove(bad)

    paragraphs: list[str] = []
    for element in tree.iter():
        if not isinstance(element.tag, str) or element.tag.lower() not in BLOCK_TAGS:
            continue
        text = " ".join(element.text_content().split())
        if text:
            paragraphs.append(text)
    return "\n\n".join(paragraphs)


def _spine_documents(book: epub.EpubBook) -> list[tuple[str, bytes]]:
    """Документы в порядке spine: именно он задаёт порядок чтения."""
    by_id = {item.get_id(): item for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)}
    documents: list[tuple[str, bytes]] = []
    for idref, _linear in book.spine:
        item = by_id.get(idref) if isinstance(idref, str) else by_id.get(idref[0])
        if item is None:
            continue
        name = Path(item.get_name()).name.lower()
        if name in NAV_NAMES:
            continue
        documents.append((name, item.get_content()))
    if not documents:  # spine пуст — берём всё, что есть, в порядке выдачи
        documents = [
            (Path(item.get_name()).name, item.get_content())
            for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)
        ]
    return documents


def import_epub(path: Path) -> ImportedBook:
    try:
        book = epub.read_epub(str(path))
    except Exception as exc:  # ebooklib бросает разные типы на битых файлах
        raise ImportError_(f"не удалось прочитать EPUB {path.name}: {exc}") from exc

    toc = _toc_titles(book)
    blocks: list[tuple[str, str]] = []
    for name, raw in _spine_documents(book):
        text = _text_of(raw)
        if not text:
            continue
        title = toc.get(name) or toc.get(str(Path(name))) or ""
        if not title:
            # Первая строка документа часто и есть заголовок главы.
            first = text.split("\n\n", 1)[0]
            title = first if len(first) <= 120 else ""
        blocks.append((title, text))

    if not blocks:
        raise ImportError_(f"в EPUB {path.name} не нашлось текста")

    meta = BookMeta(
        title=_first_meta(book, "DC", "title") or path.stem,
        author=_first_meta(book, "DC", "creator"),
        language=_first_meta(book, "DC", "language"),
        source_format="epub",
        source_file=str(path),
    )
    return ImportedBook(meta=meta, chapters=make_chapters(blocks, fallback_prefix="glava"))


__all__ = ["import_epub", "Chapter"]
