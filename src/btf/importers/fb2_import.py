"""FB2 → главы. Границы глав — верхний уровень <section>."""

from __future__ import annotations

from pathlib import Path

from lxml import etree

from btf.importers.base import BookMeta, ImportedBook, ImportError_, make_chapters


def _local(tag: str) -> str:
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def _find(node: etree._Element, name: str) -> etree._Element | None:
    for child in node:
        if _local(child.tag) == name:
            return child
    return None


def _all(node: etree._Element, name: str) -> list[etree._Element]:
    return [child for child in node if _local(child.tag) == name]


def _flat_text(node: etree._Element | None) -> str:
    if node is None:
        return ""
    return " ".join("".join(node.itertext()).split())


def _section_title(section: etree._Element) -> str:
    title = _find(section, "title")
    if title is None:
        return ""
    parts = [_flat_text(p) for p in _all(title, "p")]
    return " ".join(part for part in parts if part)


def _section_body(section: etree._Element) -> str:
    """Только собственные абзацы секции, без вложенных подразделов."""
    paragraphs = [_flat_text(p) for p in _all(section, "p")]
    poems = []
    for stanza in section.iter():
        if _local(stanza.tag) == "v":
            poems.append(_flat_text(stanza))
    lines = [text for text in paragraphs + poems if text]
    return "\n\n".join(lines)


def _walk(section: etree._Element, blocks: list[tuple[str, str]], parent_title: str = "") -> None:
    own = _section_body(section)
    title = _section_title(section) or parent_title
    if own:
        blocks.append((title, own))
    for child in _all(section, "section"):
        _walk(child, blocks, title)


def import_fb2(path: Path) -> ImportedBook:
    try:
        tree = etree.parse(str(path))
    except (etree.XMLSyntaxError, OSError) as exc:
        raise ImportError_(f"не удалось прочитать FB2 {path.name}: {exc}") from exc

    root = tree.getroot()
    description = _find(root, "description")
    title_info = _find(description, "title-info") if description is not None else None

    book_title = _flat_text(_find(title_info, "book-title")) if title_info is not None else ""
    lang = _flat_text(_find(title_info, "lang")) if title_info is not None else ""
    author = ""
    if title_info is not None:
        author_node = _find(title_info, "author")
        if author_node is not None:
            first = _flat_text(_find(author_node, "first-name"))
            last = _flat_text(_find(author_node, "last-name"))
            author = " ".join(part for part in (first, last) if part)

    blocks: list[tuple[str, str]] = []
    for body in _all(root, "body"):
        sections = _all(body, "section")
        if sections:
            for section in sections:
                _walk(section, blocks)
        else:
            text = _section_body(body)
            if text:
                blocks.append((_section_title(body) or book_title, text))

    if not blocks:
        raise ImportError_(f"в FB2 {path.name} не нашлось текста")

    meta = BookMeta(
        title=book_title or path.stem,
        author=author or None,
        language=lang or None,
        source_format="fb2",
        source_file=str(path),
    )
    return ImportedBook(meta=meta, chapters=make_chapters(blocks, fallback_prefix="glava"))
