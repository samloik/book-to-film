"""Потолок раскадровки: лимиты считаются от объёма и попадают в бриф."""

import pytest

from btf.importers.base import Chapter
from btf.models import Storyboard
from btf.planning import (
    build_brief,
    draft_storyboard,
    shot_limits,
)


def chapter_of_words(words: int, paragraphs: int = 1) -> Chapter:
    """Глава ровно из N слов: иначе лимиты проверять бессмысленно."""
    tokens = ["слово"] * words
    per_paragraph = max(1, -(-words // paragraphs))
    parts = [
        " ".join(tokens[start : start + per_paragraph])
        for start in range(0, words, per_paragraph)
    ]
    return Chapter(id="glava_01", number=1, title="Дом у обрыва", text="\n\n".join(parts))


def test_limit_formula_words_to_shots() -> None:
    chapter = chapter_of_words(1030)

    limits = shot_limits(chapter)

    assert limits["words"] == 1030
    # 74,2 с прогноза × 1,5 = 111,3 с бюджета → 15 шотов по 7 с
    assert limits["shots"] == 15
    assert limits["seconds"] == pytest.approx(105.0)
    assert limits["seconds"] <= limits["seconds_budget"]


def test_small_chapter_gets_minimum_four_shots() -> None:
    limits = shot_limits(chapter_of_words(80))

    assert limits["shots"] == 4
    assert limits["scenes"] == 1


def test_limit_mid_size_chapter() -> None:
    limits = shot_limits(chapter_of_words(400))

    assert limits["shots"] == 6
    assert limits["scenes"] == 2
    assert limits["seconds"] == pytest.approx(42.0)


def test_brief_states_concrete_numbers() -> None:
    chapter = chapter_of_words(1030)

    brief = build_brief(chapter)

    assert "Потолок для этой главы" in brief
    assert "шотов не больше 15" in brief
    assert "секунд видео" in brief
    assert "105" in brief
    assert "не больше 4 шотов в сцене" in brief


def test_brief_forbids_over_splitting() -> None:
    brief = build_brief(chapter_of_words(400))

    assert "1 шот на 40 слов" in brief
    assert "сокращай число шотов" in brief


def test_draft_respects_limit() -> None:
    chapter = chapter_of_words(1030, paragraphs=40)

    board = Storyboard.model_validate(draft_storyboard(chapter))
    limits = shot_limits(chapter)

    assert len(board.project.chapters[0].scenes) <= limits["scenes"]
    assert len(board.project.shots) <= limits["shots"]
    assert sum(shot.duration_s for shot in board.project.shots) <= limits["seconds"] * 1.15


def test_real_chapter_limit_fits_budget() -> None:
    """Регресс на «Лунный кролик»: 1034 слова — 15 шотов, а не 54."""
    limits = shot_limits(chapter_of_words(1034))

    assert limits["shots"] <= 24
    assert limits["seconds"] <= limits["seconds_budget"]

