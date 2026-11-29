"""Субтитры в сборке: мягкая дорожка и вжигание через libass."""

import json
import subprocess
from pathlib import Path

import pytest

import btf.cli as cli
from btf.assemble import assemble_board, attach_subtitles
from btf.models import Storyboard
from btf.pricing import load_prices
from btf.render import render_board
from btf.subtitles import build_cues, write_srt


def board_with_dialogue() -> Storyboard:
    data = {
        "schema_version": "1.0",
        "project": {
            "id": "subs",
            "title": "Субтитры",
            "book": {"title": "Книга", "language": "ru"},
            "chapters": [
                {
                    "id": "glava_01",
                    "number": 1,
                    "title": "Глава",
                    "scenes": [
                        {
                            "id": "sc_01_01",
                            "order": 1,
                            "title": "Сцена",
                            "shots": [
                                {
                                    "id": "sh_01_01_01",
                                    "order": 1,
                                    "beat": "план",
                                    "engine": "veo",
                                    "duration_s": 2,
                                    "prompt": "shot",
                                    "status": "planned",
                                    "audio": {"mode": "music"},
                                },
                                {
                                    "id": "sh_01_01_02",
                                    "order": 2,
                                    "beat": "реплика",
                                    "engine": "veo",
                                    "duration_s": 3,
                                    "prompt": "shot",
                                    "status": "planned",
                                    "audio": {
                                        "mode": "dialogue",
                                        "text": "Ты опять не спал?",
                                        "voice": "ru-female-warm",
                                    },
                                },
                            ],
                        }
                    ],
                }
            ],
        },
    }
    return Storyboard.model_validate(data)


def streams(path: Path) -> list[str]:
    completed = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip().splitlines()


def frame_at(path: Path, moment: float, target: Path) -> bytes:
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(moment), "-i", str(path),
         "-frames:v", "1", str(target)],
        check=True,
    )
    return target.read_bytes()


@pytest.fixture
def film(tmp_path: Path) -> tuple[Path, Path, Storyboard]:
    board = board_with_dialogue()
    clips = tmp_path / "clips"
    render_board(board, clips, load_prices())
    srt, cues = write_srt(board, tmp_path / "subtitles.srt")
    assert cues == 1
    report = assemble_board(board, clips, tmp_path / "film.mp4", tmp_path / "report.json")
    return Path(report.output), srt, board


def test_soft_track_added(film) -> None:
    film_path, srt, _board = film

    attach_subtitles(film_path, srt, mode="soft")

    codecs = streams(film_path)
    assert any("subtitle" in line for line in codecs), codecs
    assert any("mov_text" in line for line in codecs)


def test_burn_changes_picture(film, tmp_path: Path) -> None:
    film_path, srt, board = film
    cue = build_cues(board)[0]

    before = frame_at(film_path, cue.start + 0.2, tmp_path / "before.png")
    attach_subtitles(film_path, srt, mode="burn")
    after = frame_at(film_path, cue.start + 0.2, tmp_path / "after.png")

    assert before != after, "вжигание не изменило кадр"
    assert not any("subtitle" in line for line in streams(film_path))


def test_unknown_mode_rejected(film) -> None:
    film_path, srt, _board = film

    with pytest.raises(Exception, match="не поддерживается"):
        attach_subtitles(film_path, srt, mode="kiosk")


def test_missing_srt_rejected(film, tmp_path: Path) -> None:
    film_path, _srt, _board = film

    with pytest.raises(Exception, match="нет файла субтитров"):
        attach_subtitles(film_path, tmp_path / "нет.srt", mode="soft")


def test_cli_assemble_with_subtitles(tmp_path: Path, capsys) -> None:
    board = board_with_dialogue()
    clips = tmp_path / "clips"
    render_board(board, clips, load_prices())
    scene = tmp_path / "scene.yaml"
    scene.write_text(
        json.dumps(board.model_dump(mode="json", exclude_none=True), ensure_ascii=False),
        encoding="utf-8",
    )

    code = cli.main(
        [
            "assemble",
            str(scene),
            "--clips",
            str(clips),
            "--out",
            str(tmp_path / "build" / "film.mp4"),
            "--report",
            str(tmp_path / "build" / "report.json"),
            "--subtitles",
            "soft",
        ]
    )

    assert code == 0
    payload = json.loads((tmp_path / "build" / "report.json").read_text(encoding="utf-8"))
    assert payload["subtitle_mode"] == "soft"
    assert payload["subtitles"].endswith("subtitles.srt")
    assert (tmp_path / "build" / "subtitles.srt").exists()


def test_style_scales_with_frame_height(tmp_path: Path) -> None:
    from btf.assemble import subtitle_style

    small = subtitle_style(360)
    large = subtitle_style(1080)

    assert "FontSize=23" in small
    assert "FontSize=70" in large
    assert "Bold=1" in small
    # отступ снизу тоже растёт вместе с кадром
    assert "MarginV=32" in small
    assert "MarginV=97" in large


def test_video_height_probe(film) -> None:
    from btf.assemble import video_height

    film_path, _srt, _board = film
    assert video_height(film_path) == 360
