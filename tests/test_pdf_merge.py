"""Склейка фрагментов: обрывки не должны становиться главами."""

from pathlib import Path

import pytest

from btf.importers import import_book
from btf.importers.base import (
    Chapter,
    apply_book_title,
    is_weak_title,
    make_chapters,
    merge_short_chapters,
)
from btf.importers.pdf_import import clean_author, clean_title

REAL_PDF = Path(
    "/home/alex/.hermes/cache/documents/native-inputs/"
    "92e31abb89e3604b579f9456372ea70fcdb55c4055546ba736995c140fc37635/"
    "doc_a007eec2487d_Федулова_А_Лунный_кролик_Вы_и_ваш_ребёнок_2022.pdf"
)


def chapter(title: str, words: int) -> Chapter:
    return Chapter(id="tmp", number=1, title=title, text=" ".join(["слово"] * words))


def test_short_fragment_with_weak_title_merges() -> None:
    chapters = [chapter("Дом у обрыва на краю света", 800), chapter("Ч", 10)]

    merged = merge_short_chapters(chapters)

    assert len(merged) == 1
    assert merged[0].words == 810


def test_artificial_title_counts_as_weak() -> None:
    assert is_weak_title("Глава 3")
    assert is_weak_title("Ч")
    assert not is_weak_title("Лунный кролик")  # 13 знаков — уже название
    assert not is_weak_title("Не скучай, дорогой Остер!")


def test_long_chapter_is_not_merged() -> None:
    chapters = [chapter("Первая история про кролика", 800), chapter("Глава 2", 700)]

    assert len(merge_short_chapters(chapters)) == 2


def test_short_chapter_with_real_title_is_not_merged() -> None:
    chapters = [chapter("Первая история про кролика", 800), chapter("Письмо от бабушки", 300)]

    assert len(merge_short_chapters(chapters)) == 2


def test_short_chapter_with_long_title_is_kept() -> None:
    """Короткая глава с осмысленным названием — не обрывок."""
    chapters = [chapter("Первая история", 800), chapter("Не скучай, Остер!", 300)]

    assert len(merge_short_chapters(chapters)) == 2


def test_numbers_are_renumbered_after_merge() -> None:
    merged = merge_short_chapters(
        [chapter("Первая история", 800), chapter("Ч", 5), chapter("Ч2", 5)]
    )

    assert [item.number for item in merged] == [1]


def test_make_chapters_applies_merge() -> None:
    blocks = [("Дом у обрыва на краю света", " ".join(["слово"] * 800)), ("Ч", "слово " * 10)]

    chapters = make_chapters(blocks)

    assert len(chapters) == 1
    assert chapters[0].words == 810


def test_single_chapter_gets_book_title() -> None:
    chapters = [chapter("Глава 1", 900)]

    result = apply_book_title(chapters, "Лунный кролик")

    assert result[0].title == "Лунный кролик"
    assert result[0].id == "lunnyy_krolik"


def test_artificial_titles_get_book_name() -> None:
    chapters = [chapter("Глава 1", 900), chapter("Вторая история", 900)]

    result = apply_book_title(chapters, "Лунный кролик")

    assert [item.title for item in result] == ["Лунный кролик, часть 1", "Вторая история"]


def test_real_titles_are_untouched() -> None:
    chapters = [chapter("Дом у обрыва", 900), chapter("Вторая история", 900)]

    result = apply_book_title(chapters, "Лунный кролик")

    assert [item.title for item in result] == ["Дом у обрыва", "Вторая история"]


def test_junk_metadata_is_replaced_by_file_name(tmp_path: Path) -> None:
    path = tmp_path / "doc_abc123_Федулова_А_Лунный_кролик_2022.pdf"

    assert clean_title("9785001168560.pdf", path).startswith("Федулова")
    assert clean_title("Лунный кролик", path) == "Лунный кролик"
    assert clean_author("head") is None
    assert clean_author("Анна Федулова") == "Анна Федулова"


@pytest.mark.skipif(not REAL_PDF.exists(), reason="реальный PDF не загружен")
def test_real_book_has_no_fragments() -> None:
    book = import_book(REAL_PDF)

    assert len(book.chapters) <= 2, [c.title for c in book.chapters]
    assert book.words >= 1300
    assert all(len(c.title) > 12 for c in book.chapters), [c.title for c in book.chapters]
    assert book.meta.author is None  # «head» из метаданных — не автор
