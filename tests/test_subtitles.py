"""Субтитры: тайминги по раскадровке, SRT, проверка попадания в шот."""

import json
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.models import Storyboard
from btf.subtitles import (
    MIN_CUE_SECONDS,
    build_cues,
    check_timing,
    format_timestamp,
    to_srt,
    wrap_text,
    write_srt,
)

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "examples" / "reference" / "steklyannyy_sad.yaml"


def board() -> Storyboard:
    return Storyboard.model_validate(yaml.safe_load(REFERENCE.read_text(encoding="utf-8")))


def test_timestamp_format() -> None:
    assert format_timestamp(0) == "00:00:00,000"
    assert format_timestamp(14.0) == "00:00:14,000"
    assert format_timestamp(3725.456) == "01:02:05,456"


def test_cues_follow_storyboard_order() -> None:
    cues = build_cues(board())

    assert [cue.shot_id for cue in cues] == ["sh_01_03_geroinya", "sh_02_03_dvoe"]
    # 8 + 6 = 14 с до третьего шота первой главы
    assert cues[0].start == pytest.approx(14.0)
    assert cues[1].start == pytest.approx(49.0)


def test_cue_covers_the_whole_shot() -> None:
    cues = build_cues(board())

    assert cues[0].duration == pytest.approx(7.0)
    assert cues[0].duration >= MIN_CUE_SECONDS


def test_timing_check_is_clean_for_reference() -> None:
    current = board()

    assert check_timing(build_cues(current), current) == []


def test_srt_structure() -> None:
    text = to_srt(build_cues(board()))
    blocks = text.strip().split("\n\n")

    assert len(blocks) == 2
    assert blocks[0].split("\n")[0] == "1"
    assert blocks[0].split("\n")[1] == "00:00:14,000 --> 00:00:21,000"  # весь шот
    assert blocks[0].split("\n")[2] == "Ты опять не спал?"


def test_wrap_text_splits_long_lines() -> None:
    wrapped = wrap_text("Это довольно длинная реплика, которая не влезает в одну строку субтитра")

    assert "\n" in wrapped
    assert all(len(line) <= 42 for line in wrapped.split("\n"))
    assert len(wrapped.split("\n")) <= 2


def test_shot_without_text_gives_no_cue() -> None:
    cues = build_cues(board())
    cue_ids = {cue.shot_id for cue in cues}

    assert "sh_01_01_dom_wide" not in cue_ids  # музыка без реплики


def test_write_srt(tmp_path: Path) -> None:
    target = tmp_path / "build" / "subtitles.srt"

    path, count = write_srt(board(), target)

    assert path.exists() and count == 2
    assert target.read_text(encoding="utf-8").startswith("1\n00:00:14,000")


def test_cli_subtitles(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["subtitles", str(REFERENCE), "--out", "/tmp/btf-test-subs.srt"])

    captured = capsys.readouterr()
    assert code == 0
    assert "реплик 2" in captured.out
    assert Path("/tmp/btf-test-subs.srt").exists()


def test_cli_subtitles_rejects_broken_board(tmp_path: Path, capsys) -> None:
    broken = tmp_path / "bad.yaml"
    broken.write_text(json.dumps({"schema_version": "1.0"}), encoding="utf-8")

    code = cli.main(["subtitles", str(broken), "--out", str(tmp_path / "s.srt")])

    assert code == 1
    assert capsys.readouterr().err
