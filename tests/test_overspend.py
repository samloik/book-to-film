"""Перебор по секундам: факт против прогноза, отказ и --force."""

import json
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.importers.base import Chapter
from btf.planning import OVERSPEND_FACTOR, expected_seconds, overspend


def chapter_of_words(words: int) -> Chapter:
    tokens = ["слово"] * words
    parts = [" ".join(tokens[start : start + 100]) for start in range(0, words, 100)]
    return Chapter(id="glava_01", number=1, title="Глава", text="\n\n".join(parts))


def board_with_seconds(total: int, shot_seconds: int = 8) -> dict:
    shots = []
    remaining = total
    index = 1
    while remaining > 0:
        duration = min(shot_seconds, remaining)
        shots.append(
            {
                "id": f"sh_01_01_{index:02d}",
                "order": index,
                "beat": "план",
                "engine": "veo",
                "duration_s": duration,
                "prompt": "shot",
                "status": "planned",
            }
        )
        remaining -= duration
        index += 1
    return {
        "schema_version": "1.0",
        "project": {
            "id": "film",
            "title": "Фильм",
            "book": {"title": "Книга", "language": "ru"},
            "chapters": [
                {
                    "id": "glava_01",
                    "number": 1,
                    "title": "Глава",
                    "scenes": [
                        {"id": "sc_01_01", "order": 1, "title": "Сцена", "shots": shots}
                    ],
                }
            ],
        },
    }


@pytest.fixture
def chapter_file(tmp_path: Path) -> Path:
    directory = tmp_path / "chapters"
    directory.mkdir()
    chapter = chapter_of_words(1030)
    (directory / "glava_01.md").write_text(
        f"# Глава\n\n{chapter.text}", encoding="utf-8"
    )
    (directory / "book.json").write_text(
        json.dumps({"chapters": [{"id": "glava_01", "number": 1, "title": "Глава"}]}),
        encoding="utf-8",
    )
    return directory


def test_expected_seconds_from_words() -> None:
    assert expected_seconds(chapter_of_words(1000)) == pytest.approx(72.0)
    assert expected_seconds(chapter_of_words(1030)) == pytest.approx(74.2)


def test_overspend_detects_triple() -> None:
    chapter = chapter_of_words(1030)

    balance = overspend(board_with_seconds(347), chapter)

    assert balance["predicted_seconds"] == pytest.approx(74.2)
    assert balance["actual_seconds"] == pytest.approx(347)
    assert balance["ratio"] == pytest.approx(4.68)
    assert balance["exceeds"] is True


def test_normal_board_passes() -> None:
    balance = overspend(board_with_seconds(80), chapter_of_words(1030))

    assert balance["exceeds"] is False
    assert balance["ratio"] == pytest.approx(1.08)


def test_short_chapter_is_not_checked() -> None:
    """На коротком тексте прогноз шумит: 40 слов не должны блокировать 80 секунд."""
    balance = overspend(board_with_seconds(80), chapter_of_words(40))

    assert balance["exceeds"] is False


def test_cli_refuses_overspend(
    chapter_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = tmp_path / "answer.yaml"
    answer.write_text(yaml.safe_dump(board_with_seconds(347), allow_unicode=True), encoding="utf-8")
    out = tmp_path / "scenes"

    code = cli.main(
        [
            "plan",
            "glava_01",
            "--chapters",
            str(chapter_file),
            "--from",
            str(answer),
            "--out",
            str(out),
        ]
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "перебор" in captured.err
    assert "347" in captured.err and "74" in captured.err
    assert not (out / "glava_01.yaml").exists()


def test_cli_force_writes_overspend(
    chapter_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = tmp_path / "answer.yaml"
    answer.write_text(yaml.safe_dump(board_with_seconds(347), allow_unicode=True), encoding="utf-8")
    out = tmp_path / "scenes"

    code = cli.main(
        [
            "plan",
            "glava_01",
            "--chapters",
            str(chapter_file),
            "--from",
            str(answer),
            "--out",
            str(out),
            "--force",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "по --force" in captured.err
    assert (out / "glava_01.yaml").exists()


def test_cli_accepts_reasonable_board(
    chapter_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = tmp_path / "answer.yaml"
    answer.write_text(yaml.safe_dump(board_with_seconds(80), allow_unicode=True), encoding="utf-8")

    code = cli.main(
        [
            "plan",
            "glava_01",
            "--chapters",
            str(chapter_file),
            "--from",
            str(answer),
            "--out",
            str(tmp_path / "scenes"),
        ]
    )

    assert code == 0
    assert "перебор" not in capsys.readouterr().err


def test_factor_constant_is_sane() -> None:
    assert 1.0 < OVERSPEND_FACTOR <= 2.0
