"""Импорт книги: выбор адаптера по расширению."""

from __future__ import annotations

from pathlib import Path

from btf.importers.base import (
    BookMeta,
    Chapter,
    ImportedBook,
    ImportError_,
    UnsupportedFormat,
    write_book,
)
from btf.importers.docx_import import import_docx
from btf.importers.epub_import import import_epub
from btf.importers.fb2_import import import_fb2
from btf.importers.pdf_import import import_pdf

ADAPTERS = {
    ".epub": import_epub,
    ".fb2": import_fb2,
    ".pdf": import_pdf,
    ".docx": import_docx,
}

SUPPORTED = tuple(sorted(ADAPTERS))


def import_book(path: Path) -> ImportedBook:
    """Прочитать книгу поддерживаемого формата."""
    suffix = path.suffix.lower()
    adapter = ADAPTERS.get(suffix)
    if adapter is None:
        raise UnsupportedFormat(
            f"формат {suffix or '(без расширения)'} не поддерживается, "
            f"ожидается: {', '.join(SUPPORTED)}"
        )
    if not path.exists():
        raise ImportError_(f"файл не найден: {path}")
    return adapter(path)


__all__ = [
    "ADAPTERS",
    "SUPPORTED",
    "BookMeta",
    "Chapter",
    "ImportError_",
    "ImportedBook",
    "UnsupportedFormat",
    "import_book",
    "write_book",
]
