"""Процедура планирования: черновик валиден, бриф содержит всё нужное."""

import pytest

from btf.importers.base import Chapter
from btf.models import Storyboard
from btf.planning import build_brief, draft_storyboard, pick_engine, split_sentences
from btf.schema import make_validator

CHAPTER_TEXT = """\
Дом стоял на краю обрыва уже сто лет. Море шумело под ним, и ветер приносил соль.

Она поднялась по ступеням и толкнула дверь. В коридоре пахло пылью и старыми книгами.

«Ты опять не спал?» — спросила она, не оборачиваясь.
Он промолчал и посмотрел на схему связей на стене.

Ночью ветер стих. На столе лежало письмо, запечатанное сургучом.
"""


@pytest.fixture
def chapter() -> Chapter:
    return Chapter(id="dom_u_obryva", number=1, title="Дом у обрыва", text=CHAPTER_TEXT)


def test_draft_matches_schema(chapter: Chapter) -> None:
    data = draft_storyboard(chapter)
    errors = list(make_validator().iter_errors(data))

    assert errors == [], [f"{list(e.absolute_path)}: {e.message}" for e in errors]


def test_draft_loads_into_models(chapter: Chapter) -> None:
    board = Storyboard.model_validate(draft_storyboard(chapter))

    assert board.project.chapters[0].id == "dom_u_obryva"
    assert board.project.shots, "черновик не должен быть пустым"


def test_veo_shots_fit_eight_seconds(chapter: Chapter) -> None:
    board = Storyboard.model_validate(draft_storyboard(chapter))
    veo = [shot for shot in board.project.shots if shot.engine == "veo"]

    assert veo, "в главе есть люди — должен быть хотя бы один шот Veo"
    assert all(shot.duration_s <= 8 for shot in veo)


def test_ids_are_unique(chapter: Chapter) -> None:
    board = Storyboard.model_validate(draft_storyboard(chapter))
    shot_ids = [shot.id for shot in board.project.shots]
    scene_ids = [scene.id for chapter_ in board.project.chapters for scene in chapter_.scenes]

    assert len(shot_ids) == len(set(shot_ids))
    assert len(scene_ids) == len(set(scene_ids))


def test_dialogue_becomes_audio(chapter: Chapter) -> None:
    board = Storyboard.model_validate(draft_storyboard(chapter))
    dialogues = [
        shot for shot in board.project.shots if shot.audio and shot.audio.mode == "dialogue"
    ]

    assert dialogues, "в главе есть прямая речь — должен появиться dialogue"
    assert any("не спал" in (shot.audio.text or "") for shot in dialogues)


def test_engine_picks_remotion_for_scheme() -> None:
    assert pick_engine("На стене появляется схема связей персонажей") == "remotion"
    assert pick_engine("Макет дома в разрезе, объёмная модель") == "blender"
    assert pick_engine("Она обернулась и посмотрела в окно") == "veo"


def test_veo_cost_is_estimated(chapter: Chapter) -> None:
    board = Storyboard.model_validate(draft_storyboard(chapter))
    veo = [shot for shot in board.project.shots if shot.engine == "veo" and shot.cost]

    assert veo
    for shot in veo:
        assert shot.cost.estimated_usd == pytest.approx(shot.duration_s * 0.40, abs=0.01)


def test_brief_contains_rules_and_text(chapter: Chapter) -> None:
    brief = build_brief(chapter, project_id="film", book_title="Стеклянный сад")

    assert "не больше 8 секунд" in brief
    assert "negative_prompt" in brief
    assert "schema_version" in brief
    assert "Дом стоял на краю обрыва" in brief
    assert chapter.id in brief


def test_sentence_split_keeps_quotes() -> None:
    sentences = split_sentences("«Ты опять не спал?» — спросила она. Он промолчал.")

    assert len(sentences) == 2
    assert sentences[0].startswith("«Ты опять")
