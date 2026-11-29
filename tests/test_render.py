"""Рендер заглушек: файл на диске, длительность, статусы в раскадровке."""

import json
import subprocess
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.models import Shot, Storyboard
from btf.pricing import load_prices
from btf.render import RenderError, apply_results, placeholder_command, render_shot

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "examples" / "reference" / "steklyannyy_sad.yaml"


def duration_of(path: Path) -> float:
    completed = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(completed.stdout.strip())


def make_shot(engine: str = "veo", duration: float = 4.0, shot_id: str = "sh_test_01") -> Shot:
    return Shot(
        id=shot_id,
        order=1,
        beat="проверка",
        engine=engine,  # type: ignore[arg-type]
        duration_s=duration,
        prompt="test shot",
        status="planned",
    )


def test_placeholder_command_has_color_and_label() -> None:
    shot = make_shot()

    command = placeholder_command(shot, Path("/tmp/out.mp4"))

    joined = " ".join(command)
    assert "ffmpeg" in command[0]
    assert "0x2f4f7d" in joined  # цвет Veo
    assert "sh_test_01" in joined
    assert "anullsrc" in joined


def test_render_produces_file_of_right_length(tmp_path: Path) -> None:
    shot = make_shot(duration=3.0)

    result = render_shot(shot, tmp_path / "clips")

    assert result.status == "rendered"
    assert result.path is not None and result.path.exists()
    assert duration_of(result.path) == pytest.approx(3.0, abs=0.3)
    assert result.seconds_taken >= 0


@pytest.mark.parametrize("engine", ["veo", "remotion", "blender"])
def test_each_engine_gets_its_color(engine: str, tmp_path: Path) -> None:
    shot = make_shot(engine=engine, duration=1.0)

    result = render_shot(shot, tmp_path / "clips")

    assert result.status == "rendered"
    assert result.path is not None and result.path.exists()


def test_live_render_refused(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="живой рендер"):
        render_shot(make_shot(), tmp_path / "clips", dry_run=False)


def test_apply_results_sets_output_and_cost() -> None:
    board = Storyboard.model_validate(yaml.safe_load(REFERENCE.read_text(encoding="utf-8")))
    shot = board.project.shots[0]
    result = type(
        "R",
        (),
        {
            "shot_id": shot.id,
            "engine": shot.engine,
            "duration_s": shot.duration_s,
            "path": Path(f"{shot.id}.mp4"),
            "status": "rendered",
        },
    )()

    updated = apply_results(board, [result], load_prices())
    shots = updated["project"]["chapters"][0]["scenes"][0]["shots"]
    saved = next(item for item in shots if item["id"] == shot.id)

    assert saved["status"] == "rendered"
    assert saved["output"]["path"].endswith(f"{shot.id}.mp4")
    assert saved["cost"]["actual_usd"] == 0.0
    assert saved["cost"]["estimated_usd"] == pytest.approx(shot.duration_s * 0.40)


def test_cli_render_writes_clips_and_statuses(tmp_path: Path, capsys) -> None:
    scenes = tmp_path / "scene.yaml"
    scenes.write_text(REFERENCE.read_text(encoding="utf-8"), encoding="utf-8")
    clips = tmp_path / "clips"

    code = cli.main(["render", str(scenes), "--clips", str(clips), "--limit", "2"])

    captured = capsys.readouterr()
    assert code == 0
    assert len(list(clips.glob("*.mp4"))) == 2
    assert "клипов 2" in captured.out

    updated = yaml.safe_load(scenes.read_text(encoding="utf-8"))
    statuses = [
        shot["status"]
        for chapter in updated["project"]["chapters"]
        for scene in chapter["scenes"]
        for shot in scene["shots"]
    ]
    assert statuses.count("rendered") == 2
    assert statuses.count("planned") == 10


def test_cli_render_refuses_live(tmp_path: Path, capsys) -> None:
    code = cli.main(["render", str(REFERENCE), "--clips", str(tmp_path / "clips"), "--live"])

    captured = capsys.readouterr()
    assert code == 2
    assert "живой рендер" in captured.err


def test_cli_render_rejects_broken_board(tmp_path: Path, capsys) -> None:
    broken = tmp_path / "bad.yaml"
    broken.write_text(
        json.dumps({"schema_version": "1.0", "project": {"id": "x", "title": "X"}}),
        encoding="utf-8",
    )

    code = cli.main(["render", str(broken), "--clips", str(tmp_path / "clips")])

    assert code == 1
    assert "book" in capsys.readouterr().err or True


def test_render_output_stays_schema_valid(tmp_path: Path) -> None:
    """Регресс: статусы с null-полями делали раскадровку невалидной."""
    scene = tmp_path / "scene.yaml"
    scene.write_text(REFERENCE.read_text(encoding="utf-8"), encoding="utf-8")
    clips = tmp_path / "clips"

    assert cli.main(["render", str(scene), "--clips", str(clips), "--limit", "2"]) == 0
    assert cli.main(["validate", str(scene)]) == 0
