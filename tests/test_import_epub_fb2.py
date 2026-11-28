"""Импорт EPUB и FB2: фикстуры собираются в тесте, чтобы не тащить чужие книги."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ebooklib import epub

from btf.cli import main
from btf.importers import ImportError_, UnsupportedFormat, import_book, write_book

EPUB_BODY = """<html xmlns="http://www.w3.org/1999/xhtml"><body>
<h1>{heading}</h1>
<p>{first}</p>
<p>{second}</p>
</body></html>"""

FB2_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
  <description>
    <title-info>
      <book-title>Стеклянный сад</book-title>
      <author><first-name>Тест</first-name><last-name>Автор</last-name></author>
      <lang>ru</lang>
    </title-info>
  </description>
  <body>
    <section>
      <title><p>Дом у обрыва</p></title>
      <p>Дом стоял на краю обрыва уже сто лет.</p>
      <p>Море шумело под ним.</p>
    </section>
    <section>
      <title><p>Стеклянный сад</p></title>
      <p>Сад был под стеклом, и в нём всегда было лето.</p>
      <p>Она открыла дверь и вошла.</p>
    </section>
  </body>
</FictionBook>
"""


@pytest.fixture
def epub_file(tmp_path: Path) -> Path:
    book = epub.EpubBook()
    book.set_identifier("test-book-1")
    book.set_title("Стеклянный сад")
    book.set_language("ru")
    book.add_author("Тест Автор")

    chapters = []
    for index, (heading, first) in enumerate(
        [("Дом у обрыва", "Дом стоял на краю обрыва."), ("Стеклянный сад", "Сад был под стеклом.")],
        start=1,
    ):
        item = epub.EpubHtml(title=heading, file_name=f"ch{index}.xhtml", lang="ru")
        item.content = EPUB_BODY.format(
            heading=heading, first=first, second="Вторая строка абзаца."
        )
        book.add_item(item)
        chapters.append(item)

    book.toc = tuple(epub.Link(item.file_name, item.title, item.file_name) for item in chapters)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", *chapters]

    target = tmp_path / "steklyannyy_sad.epub"
    epub.write_epub(str(target), book)
    return target


@pytest.fixture
def fb2_file(tmp_path: Path) -> Path:
    target = tmp_path / "steklyannyy_sad.fb2"
    target.write_text(FB2_TEMPLATE, encoding="utf-8")
    return target


def test_epub_chapters_come_from_toc(epub_file: Path) -> None:
    book = import_book(epub_file)

    assert book.meta.title == "Стеклянный сад"
    assert book.meta.language == "ru"
    assert book.meta.author == "Тест Автор"
    assert [chapter.title for chapter in book.chapters] == ["Дом у обрыва", "Стеклянный сад"]
    assert [chapter.id for chapter in book.chapters] == ["dom_u_obryva", "steklyannyy_sad"]
    assert [chapter.number for chapter in book.chapters] == [1, 2]


def test_epub_text_is_paragraphs_not_markup(epub_file: Path) -> None:
    book = import_book(epub_file)
    text = book.chapters[0].text

    assert "Дом стоял на краю обрыва." in text
    assert "<p>" not in text and "&" not in text
    assert "\n\n" in text


def test_fb2_sections_become_chapters(fb2_file: Path) -> None:
    book = import_book(fb2_file)

    assert book.meta.title == "Стеклянный сад"
    assert book.meta.author == "Тест Автор"
    assert book.meta.language == "ru"
    assert [chapter.title for chapter in book.chapters] == ["Дом у обрыва", "Стеклянный сад"]
    assert "Море шумело под ним." in book.chapters[0].text


def test_word_counts_are_real(epub_file: Path, fb2_file: Path) -> None:
    epub_book = import_book(epub_file)
    fb2_book = import_book(fb2_file)

    assert all(chapter.words > 0 for chapter in epub_book.chapters)
    assert epub_book.words == sum(chapter.words for chapter in epub_book.chapters)
    assert fb2_book.words == sum(chapter.words for chapter in fb2_book.chapters)


def test_write_book_creates_files_and_manifest(epub_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "chapters"
    book = import_book(epub_file)

    payload = write_book(book, out)

    assert (out / "book.json").exists()
    assert (out / "dom_u_obryva.md").exists()
    assert (out / "steklyannyy_sad.md").exists()
    assert payload["total_words"] == book.words
    assert payload["chapters"][0]["id"] == "dom_u_obryva"
    on_disk = json.loads((out / "book.json").read_text(encoding="utf-8"))
    assert on_disk == payload


def test_unsupported_format_is_explicit(tmp_path: Path) -> None:
    target = tmp_path / "book.txt"
    target.write_text("текст", encoding="utf-8")

    with pytest.raises(UnsupportedFormat, match="не поддерживается"):
        import_book(target)


def test_broken_fb2_reports_clearly(tmp_path: Path) -> None:
    target = tmp_path / "broken.fb2"
    target.write_text("<FictionBook><body>", encoding="utf-8")

    with pytest.raises(ImportError_, match="не удалось прочитать FB2"):
        import_book(target)


def test_cli_import_writes_chapters(
    epub_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "chapters"

    code = main(["import", str(epub_file), "--out", str(out)])

    captured = capsys.readouterr()
    assert code == 0
    assert "глав 2" in captured.out
    assert "dom_u_obryva.md" in captured.out
    assert len(list(out.glob("*.md"))) == 2
