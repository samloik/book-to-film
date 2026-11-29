"""Точность сборки: ошибка не должна расти с числом клипов."""

import json
from pathlib import Path

import pytest

from btf.assemble import TOLERANCE_S, assemble_board, ffprobe_duration
from btf.models import Storyboard
from btf.pricing import load_prices
from btf.render import frame_duration, render_board


def board_of(count: int, duration: float) -> Storyboard:
    shots = [
        {
            "id": f"sh_01_01_{index:02d}",
            "order": index,
            "beat": "план",
            "engine": "veo" if index % 2 else "remotion",
            "duration_s": duration,
            "prompt": "shot",
            "status": "planned",
        }
        for index in range(1, count + 1)
    ]
    data = {
        "schema_version": "1.0",
        "project": {
            "id": "exact",
            "title": "Точность",
            "book": {"title": "Книга", "language": "ru"},
            "chapters": [
                {
                    "id": "glava_01",
                    "number": 1,
                    "title": "Глава",
                    "scenes": [{"id": "sc_01_01", "order": 1, "title": "Сцена", "shots": shots}],
                }
            ],
        },
    }
    return Storyboard.model_validate(data)


@pytest.mark.parametrize(
    "requested,expected_frames",
    [(8, 192), (7, 168), (6, 144), (0.5, 12), (4.2, 101)],
)
def test_frame_duration_rounds_to_frames(requested: float, expected_frames: int) -> None:
    frames, exact = frame_duration(requested)

    assert frames == expected_frames
    assert exact == pytest.approx(frames / 24)


def test_short_durations_become_exact() -> None:
    _, exact = frame_duration(0.25)

    assert exact == pytest.approx(6 / 24)


def test_twenty_four_clips_do_not_drift(tmp_path: Path) -> None:
    board = board_of(24, 0.5)
    clips = tmp_path / "clips"
    render_board(board, clips, load_prices())

    report = assemble_board(board, clips, tmp_path / "film.mp4", tmp_path / "report.json")

    assert report.expected_seconds == pytest.approx(12.0)
    assert report.material_seconds == pytest.approx(12.0, abs=0.1)
    assert abs(report.delta_seconds) <= TOLERANCE_S
    assert report.within_tolerance is True

    payload = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert payload["within_tolerance"] is True
    assert payload["tolerance_seconds"] == TOLERANCE_S


def test_many_clips_keep_tolerance(tmp_path: Path) -> None:
    """Сорок коротких клипов: раньше ошибка росла линейно, теперь стоит на месте."""
    board = board_of(40, 0.25)
    clips = tmp_path / "clips"
    render_board(board, clips, load_prices())

    report = assemble_board(board, clips, tmp_path / "film.mp4", tmp_path / "report.json")

    assert report.expected_seconds == pytest.approx(10.0)
    assert abs(report.delta_seconds) <= TOLERANCE_S
    assert ffprobe_duration(tmp_path / "film.mp4") == pytest.approx(10.0, abs=0.2)
