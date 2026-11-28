"""Эталонная раскадровка: образец качества, закреплённый тестом."""

import json
from pathlib import Path

import pytest
import yaml

from btf.models import Storyboard
from btf.schema import load_schema, make_validator

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "examples" / "reference" / "steklyannyy_sad.yaml"


@pytest.fixture(scope="module")
def data() -> dict:
    return yaml.safe_load(REFERENCE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def board(data: dict) -> Storyboard:
    return Storyboard.model_validate(data)


def test_matches_schema(data: dict) -> None:
    errors = list(make_validator(load_schema()).iter_errors(data))

    assert errors == [], [f"{list(e.absolute_path)}: {e.message}" for e in errors]


def test_shape_is_two_chapters_six_scenes_twelve_shots(board: Storyboard) -> None:
    project = board.project
    scenes = [scene for chapter in project.chapters for scene in chapter.scenes]

    assert len(project.chapters) == 2
    assert len(scenes) == 6
    assert len(project.shots) == 12


def test_all_three_engines_present(board: Storyboard) -> None:
    engines = {shot.engine for shot in board.project.shots}

    assert engines == {"veo", "remotion", "blender"}


def test_veo_shots_fit_eight_seconds(board: Storyboard) -> None:
    veo = [shot for shot in board.project.shots if shot.engine == "veo"]

    assert veo, "в эталоне должны быть шоты Veo"
    assert all(shot.duration_s <= 8 for shot in veo)


def test_audio_covers_dialogue_and_music(board: Storyboard) -> None:
    modes = {shot.audio.mode for shot in board.project.shots if shot.audio}

    assert {"dialogue", "music"} <= modes
    dialogue = [
        shot for shot in board.project.shots if shot.audio and shot.audio.mode == "dialogue"
    ]
    assert all(shot.audio.text for shot in dialogue), "у реплики должен быть текст"


def test_durations_by_engine(board: Storyboard) -> None:
    assert board.project.duration_by_engine() == {"veo": 50.0, "remotion": 18.0, "blender": 11.0}
    assert sum(shot.duration_s for shot in board.project.shots) == 79.0


def test_cost_estimate_matches_veo_seconds(board: Storyboard) -> None:
    """50 секунд Veo по 0,40 $/с — это 20 долларов, ровно как в эталоне."""
    veo_seconds = board.project.duration_by_engine()["veo"]
    estimated = sum(
        shot.cost.estimated_usd
        for shot in board.project.shots
        if shot.cost and shot.cost.estimated_usd
    )

    assert estimated == pytest.approx(veo_seconds * 0.40)
    assert estimated == pytest.approx(20.0)


def test_reference_ids_are_unique(board: Storyboard) -> None:
    ids = [shot.id for shot in board.project.shots]

    assert len(ids) == len(set(ids))


def test_reference_is_valid_yaml_json_pair() -> None:
    """Файл читается и как YAML, и как JSON-совместимый словарь — без сюрпризов типов."""
    data = yaml.safe_load(REFERENCE.read_text(encoding="utf-8"))

    assert json.dumps(data, ensure_ascii=False)  # сериализуется
    assert data["schema_version"] == "1.0"
