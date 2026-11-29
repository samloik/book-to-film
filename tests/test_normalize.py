"""Нормализация: переносы, мусор, абзацы, кириллица, сходимость слов."""

from pathlib import Path

import pytest

from btf.importers import import_book, write_book
from btf.normalize import (
    cyrillic_ratio,
    dehyphenate,
    find_repeated_lines,
    looks_broken,
    normalize_text,
    word_delta,
    words,
)

DIRTY = """Дом стоял на краю об-
рыва уже сто лет.

Колонтитул книги

12

Море шумело под ним, и ветер приносил соль.
"""


def test_dehyphenation_joins_split_words() -> None:
    assert dehyphenate("на краю об-\nрыва") == "на краю обрыва"
    assert dehyphenate("сло - \nво") == "слово"
    # настоящий дефис без переноса не трогаем
    assert dehyphenate("какой-то") == "какой-то"


def test_invisible_characters_removed() -> None:
    text = "при\u00adмер\u00a0текста\ufeff"

    cleaned = normalize_text(text)

    assert cleaned == "пример текста"


def test_page_numbers_and_footers_dropped() -> None:
    texts = [
        "Колонтитул книги\nтекст один",
        "Колонтитул книги\nтекст два",
        "Колонтитул книги\nтекст три",
    ]
    repeated = find_repeated_lines(texts)

    cleaned = normalize_text(DIRTY, repeated)

    assert "12" not in cleaned.split("\n\n")
    assert "Колонтитул книги" not in cleaned
    assert "обрыва уже сто лет" in cleaned


def test_single_newlines_become_spaces() -> None:
    text = "Первая строка\nпродолжение строки.\n\nНовый абзац."

    cleaned = normalize_text(text)

    assert cleaned == "Первая строка продолжение строки.\n\nНовый абзац."


def test_cyrillic_ratio_catches_mojibake() -> None:
    assert cyrillic_ratio("Обычный русский текст") > 0.9
    assert looks_broken("Ð¡Ñ‚ÐµÐºÐ»ÑÐ½Ð½Ñ‹Ð¹ ÑÐ°Ð´")
    assert not looks_broken("Стеклянный сад")


def test_word_loss_within_one_percent() -> None:
    """Чистка невидимых символов и абзацев слов не теряет."""
    text = "Дом\u00a0стоял на краю обрыва.\nМоре шумело под ним, и ветер приносил соль."

    before = words(text)
    after = words(normalize_text(text))

    assert after == before
    assert abs(word_delta(before, after)) <= 1.0


def test_hyphen_join_reduces_word_count_but_keeps_text() -> None:
    """Склейка переноса уменьшает счёт слов на единицу — это норма, не потеря."""
    text = "Дом стоял на краю об-\nрыва"

    assert normalize_text(text) == "Дом стоял на краю обрыва"
    assert words(text) - words(normalize_text(text)) == 1


def test_repeated_lines_need_several_chapters() -> None:
    texts = [
        "Мой колонтитул\nПервая глава текст",
        "Мой колонтитул\nВторая глава текст",
        "Мой колонтитул\nТретья глава текст",
    ]

    assert find_repeated_lines(texts) == {"Мой колонтитул"}
    # на двух главах статистики нет — ничего не удаляем
    assert find_repeated_lines(texts[:2]) == set()


def test_write_book_reports_delta_and_warnings(tmp_path: Path) -> None:
    class Meta:
        title = "Книга"
        author = None
        language = "ru"
        source_format = "test"
        source_file = "test.epub"

    class Book:
        meta = Meta()
        chapters = []
        skipped_pages: list[int] = []

    from btf.importers.base import Chapter

    Book.chapters = [
        Chapter(id="glava_1", number=1, title="Глава 1", text=DIRTY),
        Chapter(id="glava_2", number=2, title="Глава 2", text="Второй текст главы."),
    ]

    payload = write_book(Book(), tmp_path / "chapters")

    assert payload["normalized"] is True
    assert payload["total_words"] < payload["total_words_raw"]  # ушли номер и колонтитул
    assert isinstance(payload["word_delta_pct"], float)
    assert payload["warnings"] == []  # короткие тексты не спамим ложными тревогами
    assert (tmp_path / "chapters" / "glava_1.md").exists()
    assert "-\n" not in (tmp_path / "chapters" / "glava_1.md").read_text(encoding="utf-8")


def test_import_normalizes_end_to_end(tmp_path: Path) -> None:
    from ebooklib import epub

    book = epub.EpubBook()
    book.set_identifier("clean-me")
    book.set_title("Грязный текст")
    book.set_language("ru")
    item = epub.EpubHtml(title="Глава 1", file_name="ch1.xhtml", lang="ru")
    item.content = "<html><body><p>Дом стоял на краю об-</p><p>рыва.</p></body></html>"
    book.add_item(item)
    book.toc = (epub.Link(item.file_name, item.title, item.file_name),)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", item]
    source = tmp_path / "dirty.epub"
    epub.write_epub(str(source), book)

    imported = import_book(source)
    payload = write_book(imported, tmp_path / "chapters")

    text = (tmp_path / "chapters" / "glava_1.md").read_text(encoding="utf-8")
    assert "об-рыва" not in text and "об-\n" not in text
    assert payload["warnings"] == [] or all("колонтитул" in w for w in payload["warnings"])


@pytest.mark.parametrize("value,expected", [(10, 9), (100, 99), (0, 0)])
def test_word_delta_math(value: int, expected: int) -> None:
    after = expected
    assert round(word_delta(value, after), 1) == pytest.approx(
        round((after - value) * 100 / value, 1) if value else 0.0
    )
