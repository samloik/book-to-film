"""Импорт PDF и DOCX: заголовки, оглавление, отсутствие текстового слоя."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from docx import Document

from btf.cli import main
from btf.importers import ImportError_, import_book

# Встроенные шрифты pymupdf не содержат кириллицы: текст превратился бы в «···».
CYRILLIC_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def write_line(page: pymupdf.Page, y: float, text: str, size: float) -> None:
    page.insert_text((72, y), text, fontsize=size, fontname="dejavu", fontfile=CYRILLIC_FONT)


@pytest.fixture
def docx_file(tmp_path: Path) -> Path:
    document = Document()
    document.core_properties.title = "Стеклянный сад"
    document.core_properties.author = "Тест Автор"

    document.add_heading("Дом у обрыва", level=1)
    document.add_paragraph("Дом стоял на краю обрыва уже сто лет.")
    document.add_paragraph("Море шумело под ним.")
    document.add_heading("Стеклянный сад", level=1)
    document.add_paragraph("Сад был под стеклом, и в нём всегда было лето.")

    target = tmp_path / "rukopis.docx"
    document.save(str(target))
    return target


@pytest.fixture
def pdf_with_toc(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    for heading, body in [
        ("Дом у обрыва", "Дом стоял на краю обрыва уже сто лет."),
        ("Стеклянный сад", "Сад был под стеклом, и в нём всегда было лето."),
    ]:
        page = doc.new_page()
        write_line(page, 90, heading, 24)
        write_line(page, 140, body, 11)
    doc.set_toc([[1, "Дом у обрыва", 1], [1, "Стеклянный сад", 2]])
    doc.set_metadata({"title": "Стеклянный сад", "author": "Тест Автор"})

    target = tmp_path / "s_toc.pdf"
    doc.save(str(target))
    doc.close()
    return target


@pytest.fixture
def pdf_without_toc(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    write_line(page, 90, "Дом у обрыва", 24)
    write_line(page, 140, "Дом стоял на краю обрыва уже сто лет.", 11)
    write_line(page, 170, "Море шумело под ним.", 11)

    page2 = doc.new_page()
    write_line(page2, 90, "Стеклянный сад", 24)
    write_line(page2, 140, "Сад был под стеклом, и в нём всегда было лето.", 11)

    target = tmp_path / "bez_toc.pdf"
    doc.save(str(target))
    doc.close()
    return target


@pytest.fixture
def scanned_pdf(tmp_path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(50, 50, 400, 400), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))

    target = tmp_path / "skan.pdf"
    doc.save(str(target))
    doc.close()
    return target


def test_docx_chapters_from_headings(docx_file: Path) -> None:
    book = import_book(docx_file)

    assert book.meta.title == "Стеклянный сад"
    assert book.meta.author == "Тест Автор"
    assert [chapter.title for chapter in book.chapters] == ["Дом у обрыва", "Стеклянный сад"]
    assert "Море шумело под ним." in book.chapters[0].text


def test_docx_numeric_headings_without_styles(tmp_path: Path) -> None:
    document = Document()
    document.add_paragraph("Глава 1. Начало")
    document.add_paragraph("Первое предложение главы.")
    document.add_paragraph("Глава 2. Продолжение")
    document.add_paragraph("Второе предложение главы.")

    target = tmp_path / "numerator.docx"
    document.save(str(target))

    book = import_book(target)

    assert [chapter.title for chapter in book.chapters] == [
        "Глава 1. Начало",
        "Глава 2. Продолжение",
    ]


def test_pdf_uses_bookmarks_for_chapters(pdf_with_toc: Path) -> None:
    book = import_book(pdf_with_toc)

    assert book.meta.title == "Стеклянный сад"
    assert [chapter.title for chapter in book.chapters] == ["Дом у обрыва", "Стеклянный сад"]
    assert "сто лет" in book.chapters[0].text


def test_pdf_without_bookmarks_splits_by_font(pdf_without_toc: Path) -> None:
    book = import_book(pdf_without_toc)

    assert len(book.chapters) == 2
    assert book.chapters[0].title == "Дом у обрыва"
    assert "Море шумело" in book.chapters[0].text
    assert "стеклом" in book.chapters[1].text


def test_scanned_pdf_gets_clear_warning(scanned_pdf: Path) -> None:
    with pytest.raises(ImportError_, match="OCR"):
        import_book(scanned_pdf)


def test_cli_imports_docx(
    docx_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "chapters"

    code = main(["import", str(docx_file), "--out", str(out)])

    captured = capsys.readouterr()
    assert code == 0
    assert "глав 2" in captured.out
    assert (out / "book.json").exists()


def test_pdf_page_numbers_are_one_based(pdf_with_toc: Path) -> None:
    """Регресс: оглавление PDF нумерует страницы с единицы, индекс списка — с нуля."""
    book = import_book(pdf_with_toc)

    assert "сто лет" in book.chapters[0].text
    assert "лето" in book.chapters[1].text
