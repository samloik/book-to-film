"""Фильтр служебных страниц PDF: обложки, титул, реклама, QR."""

from pathlib import Path

import pymupdf
import pytest

from btf.importers import import_book
from btf.importers.pdf_import import is_service_page

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
REAL_PDF = Path(
    "/home/alex/.hermes/cache/documents/native-inputs/"
    "92e31abb89e3604b579f9456372ea70fcdb55c4055546ba736995c140fc37635/"
    "doc_a007eec2487d_Федулова_А_Лунный_кролик_Вы_и_ваш_ребёнок_2022.pdf"
)

STORY = (
    "Дом стоял на краю обрыва уже сто лет, и море шумело под ним. "
    "Она поднималась по ступеням и считала каждую трещину в стене."
)


def write_line(page: pymupdf.Page, y: float, text: str, size: float) -> None:
    page.insert_text((72, y), text, fontsize=size, fontname="dejavu", fontfile=FONT)


def test_short_page_is_service() -> None:
    assert is_service_page("Лунный кролик")
    assert is_service_page("   ")


def test_isbn_page_is_service() -> None:
    text = "ISBN 978-5-00116-856-0\nУДК 821.161.1\nББК 84(2Рос=Рус)6\nВсе права защищены."

    assert is_service_page(text)


def test_qr_page_is_service() -> None:
    text = "Под QR-кодом тебя ждёт аудиоверсия сказки и раскраски для малыша."

    assert is_service_page(text)


def test_latin_marketing_page_is_service() -> None:
    text = (
        "Follow us on Instagram and Facebook, subscribe to our newsletter, "
        "download the app and get a free coloring book for your kids today."
    )

    assert is_service_page(text)


def test_normal_prose_is_not_service() -> None:
    assert not is_service_page(STORY * 3)


@pytest.fixture
def pdf_with_service_pages(tmp_path: Path) -> Path:
    doc = pymupdf.open()

    cover = doc.new_page()
    write_line(cover, 100, "Лунный кролик", 28)

    isbn = doc.new_page()
    write_line(isbn, 100, "ISBN 978-5-00116-856-0", 12)
    write_line(isbn, 130, "УДК 821.161.1 ББК 84", 12)

    story_one = doc.new_page()
    write_line(story_one, 90, "Не скучай, Остер!", 24)
    write_line(story_one, 140, STORY, 11)
    write_line(story_one, 170, STORY, 11)

    story_two = doc.new_page()
    write_line(story_two, 90, "Лунный камень", 24)
    write_line(story_two, 140, STORY, 11)
    write_line(story_two, 170, STORY, 11)

    gifts = doc.new_page()
    write_line(gifts, 100, "КНИГИ В ПОДАРОК", 18)
    write_line(gifts, 130, "Закажите всю серию на сайте издательства", 11)

    target = tmp_path / "kniga.pdf"
    doc.save(str(target))
    doc.close()
    return target


def test_service_pages_do_not_become_chapters(pdf_with_service_pages: Path) -> None:
    book = import_book(pdf_with_service_pages)

    titles = [chapter.title for chapter in book.chapters]
    assert titles == ["Не скучай, Остер!", "Лунный камень"]
    assert all("КНИГИ В ПОДАРОК" not in chapter.text for chapter in book.chapters)
    assert all("ISBN" not in chapter.text for chapter in book.chapters)
    assert book.skipped_pages == [1, 2, 5]


def test_service_pages_reported_in_book_json(
    pdf_with_service_pages: Path, tmp_path: Path
) -> None:
    from btf.importers import write_book

    book = import_book(pdf_with_service_pages)
    payload = write_book(book, tmp_path / "chapters")

    assert any("служебных страниц" in warning for warning in payload["warnings"])


@pytest.mark.skipif(not REAL_PDF.exists(), reason="реальный PDF не загружен")
def test_real_book_loses_service_chapters() -> None:
    book = import_book(REAL_PDF)

    assert len(book.chapters) <= 3, [c.title for c in book.chapters]
    assert book.skipped_pages, "служебные страницы должны быть пропущены"
    joined = " ".join(chapter.text for chapter in book.chapters).lower()
    for marker in ("книги в подарок", "isbn", "все права защищены"):
        assert marker not in joined
    assert book.words >= 1200
