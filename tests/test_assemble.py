"""Сборка фильма: склейка, длительность, отчёт ok/missing, титры и музыка."""

import json
import subprocess
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.assemble import AssembleError, assemble_board, collect_clips, ffprobe_duration
from btf.models import Storyboard
from btf.pricing import load_prices
from btf.render import render_board

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "examples" / "reference" / "steklyannyy_sad.yaml"


def board() -> Storyboard:
    return Storyboard.model_validate(yaml.safe_load(REFERENCE.read_text(encoding="utf-8")))


@pytest.fixture
def rendered(tmp_path: Path) -> tuple[Storyboard, Path]:
    """Отрендеренные заглушки для первых трёх шотов."""
    clips = tmp_path / "clips"
    current = board()
    render_board(current, clips, load_prices(), limit=3)
    return current, clips


def test_collect_clips_reports_missing(rendered: tuple[Storyboard, Path]) -> None:
    current, clips = rendered

    ok, missing = collect_clips(current, clips)

    assert len(ok) == 3
    assert len(missing) == 9
    assert all(clip.ok for clip in ok)
    assert all(not clip.ok for clip in missing)


def test_assemble_refuses_when_clips_missing(
    rendered: tuple[Storyboard, Path], tmp_path: Path
) -> None:
    current, clips = rendered

    with pytest.raises(AssembleError, match="нет клипов"):
        assemble_board(current, clips, tmp_path / "film.mp4", tmp_path / "report.json")


def test_assemble_partial_with_allow_missing(
    rendered: tuple[Storyboard, Path], tmp_path: Path
) -> None:
    current, clips = rendered
    output = tmp_path / "build" / "film.mp4"
    report_path = tmp_path / "build" / "report.json"

    report = assemble_board(
        current, clips, output, report_path, allow_missing=True, title="Стеклянный сад"
    )

    assert output.exists()
    assert report.actual_seconds == pytest.approx(report.expected_seconds, abs=0.5)
    assert len(report.ok) == 3
    assert len(report.missing) == 9
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["shots_ok"] == 3
    assert payload["shots_missing"] == 9
    assert payload["title"] == "Стеклянный сад"
    assert ffprobe_duration(output) == pytest.approx(report.expected_seconds, abs=0.5)


def test_full_reference_assembly_matches_plan(tmp_path: Path) -> None:
    current = board()
    clips = tmp_path / "clips"
    render_board(current, clips, load_prices())
    output = tmp_path / "build" / "film.mp4"

    report = assemble_board(current, clips, output, tmp_path / "build" / "report.json")

    assert len(report.ok) == 12 and not report.missing
    assert report.expected_seconds == pytest.approx(79.0)
    assert report.actual_seconds == pytest.approx(79.0, abs=0.5)
    assert abs(report.delta_seconds) <= 0.5


def test_order_follows_storyboard(tmp_path: Path) -> None:
    current = board()
    clips = tmp_path / "clips"
    render_board(current, clips, load_prices())
    output = tmp_path / "build" / "film.mp4"
    assemble_board(current, clips, output, tmp_path / "build" / "report.json")

    probes = []
    for shot in current.project.shots[:3]:
        completed = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(clips / f"{shot.id}.mp4"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        probes.append(float(completed.stdout.strip()))

    assert sum(probes) < ffprobe_duration(output)


def test_music_overlay(tmp_path: Path) -> None:
    current = board()
    clips = tmp_path / "clips"
    render_board(current, clips, load_prices(), limit=2)

    music = tmp_path / "music.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=6",
            "-c:a",
            "aac",
            str(music),
        ],
        check=True,
    )

    output = tmp_path / "build" / "film.mp4"
    report = assemble_board(
        current,
        clips,
        output,
        tmp_path / "build" / "report.json",
        music=music,
        allow_missing=True,
    )

    assert output.exists()
    assert report.music is not None


def test_missing_music_file_is_error(rendered: tuple[Storyboard, Path], tmp_path: Path) -> None:
    current, clips = rendered

    with pytest.raises(AssembleError, match="нет файла музыки"):
        assemble_board(
            current,
            clips,
            tmp_path / "film.mp4",
            tmp_path / "report.json",
            music=tmp_path / "нет.m4a",
            allow_missing=True,
        )


def test_cli_assemble_produces_film_and_report(tmp_path: Path, capsys) -> None:
    scene = tmp_path / "scene.yaml"
    scene.write_text(REFERENCE.read_text(encoding="utf-8"), encoding="utf-8")
    clips = tmp_path / "clips"
    cli.main(["render", str(scene), "--clips", str(clips)])

    output = tmp_path / "build" / "film.mp4"
    report = tmp_path / "build" / "report.json"
    code = cli.main(
        [
            "assemble",
            str(scene),
            "--clips",
            str(clips),
            "--out",
            str(output),
            "--report",
            str(report),
            "--title",
            "Стеклянный сад",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert output.exists()
    assert "клипов 12" in captured.out
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["shots_missing"] == 0
    assert payload["title"] == "Стеклянный сад"
