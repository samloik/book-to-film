"""Команда btf plan: бриф, ответ модели, черновик и проверка после записи."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.answer import AnswerError, extract_yaml, parse_answer
from btf.planning import read_chapter_file

CHAPTER_TEXT = """\
Дом стоял на краю обрыва уже сто лет. Море шумело под ним.

«Ты опять не спал?» — спросила она, не оборачиваясь.

На стене висела схема связей, нарисованная мелом.
"""

GOOD_ANSWER = """\
schema_version: "1.0"
project:
  id: film
  title: Стеклянный сад
  book: {title: Стеклянный сад, language: ru}
  chapters:
    - id: dom_u_obryva
      number: 1
      title: Дом у обрыва
      scenes:
        - id: sc_01_01
          order: 1
          title: Дом на обрыве
          shots:
            - id: sh_01_01_01
              order: 1
              beat: общий план дома в тумане
              engine: veo
              duration_s: 8
              prompt: wide shot of a cliff house in fog
              negative_prompt: text, watermark
              status: planned
              audio: {mode: none}
"""

BAD_ANSWER = GOOD_ANSWER.replace("duration_s: 8", "duration_s: 12")


@pytest.fixture
def chapters(tmp_path: Path) -> Path:
    directory = tmp_path / "chapters"
    directory.mkdir()
    (directory / "dom_u_obryva.md").write_text(
        "# Дом у обрыва\n\n" + CHAPTER_TEXT, encoding="utf-8"
    )
    (directory / "book.json").write_text(
        json.dumps({"chapters": [{"id": "dom_u_obryva", "number": 1, "title": "Дом у обрыва"}]}),
        encoding="utf-8",
    )
    return directory


def test_read_chapter_file_parses_title_and_number(chapters: Path) -> None:
    chapter = read_chapter_file(chapters / "dom_u_obryva.md")

    assert chapter.id == "dom_u_obryva"
    assert chapter.title == "Дом у обрыва"
    assert chapter.number == 1
    assert "Море шумело" in chapter.text
    assert not chapter.text.startswith("#")


def test_plan_draft_writes_valid_yaml(
    chapters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        ["plan", "dom_u_obryva", "--chapters", str(chapters), "--out", str(tmp_path / "scenes")]
    )

    captured = capsys.readouterr()
    target = tmp_path / "scenes" / "dom_u_obryva.yaml"
    assert code == 0
    assert target.exists()
    assert "шотов" in captured.out and "Veo" in captured.out
    assert cli.main(["validate", str(target)]) == 0


def test_plan_brief_only(
    chapters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        [
            "plan",
            "dom_u_obryva",
            "--chapters",
            str(chapters),
            "--brief",
            "--briefs",
            str(tmp_path / "briefs"),
            "--out",
            str(tmp_path / "scenes"),
        ]
    )

    captured = capsys.readouterr()
    brief = tmp_path / "briefs" / "dom_u_obryva.md"
    assert code == 0
    assert brief.exists()
    assert "veo" in brief.read_text(encoding="utf-8")
    assert not (tmp_path / "scenes").exists()
    assert "бриф" in captured.out


def test_plan_from_good_answer(
    chapters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = tmp_path / "answer.yaml"
    answer.write_text(GOOD_ANSWER, encoding="utf-8")

    code = cli.main(
        [
            "plan",
            "dom_u_obryva",
            "--chapters",
            str(chapters),
            "--from",
            str(answer),
            "--out",
            str(tmp_path / "scenes"),
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "шотов 1" in captured.out
    saved = yaml.safe_load((tmp_path / "scenes" / "dom_u_obryva.yaml").read_text(encoding="utf-8"))
    assert saved["project"]["chapters"][0]["scenes"][0]["shots"][0]["engine"] == "veo"


def test_plan_from_bad_answer_writes_nothing(
    chapters: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = tmp_path / "answer.yaml"
    answer.write_text(BAD_ANSWER, encoding="utf-8")

    code = cli.main(
        [
            "plan",
            "dom_u_obryva",
            "--chapters",
            str(chapters),
            "--from",
            str(answer),
            "--out",
            str(tmp_path / "scenes"),
        ]
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "duration_s" in captured.err
    assert not (tmp_path / "scenes" / "dom_u_obryva.yaml").exists()


def test_plan_via_hermes_retries_once(
    chapters: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    answers = [BAD_ANSWER, GOOD_ANSWER]
    calls: list[str] = []

    def fake_hermes(prompt: str, timeout: int = 300) -> str:
        calls.append(prompt)
        return f"```yaml\n{answers[len(calls) - 1]}```\n\nПояснение: всё готово."

    monkeypatch.setattr(cli, "_run_hermes", fake_hermes)

    code = cli.main(
        [
            "plan",
            "dom_u_obryva",
            "--chapters",
            str(chapters),
            "--via",
            "--out",
            str(tmp_path / "scenes"),
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert len(calls) == 2
    assert "невалиден" in calls[1]
    assert "duration_s" in calls[1]
    assert (tmp_path / "scenes" / "dom_u_obryva.yaml").exists()
    assert "шотов 1" in captured.out


def test_plan_via_hermes_gives_up(
    chapters: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr(cli, "_run_hermes", lambda prompt, timeout=300: "не YAML вообще")

    code = cli.main(
        [
            "plan",
            "dom_u_obryva",
            "--chapters",
            str(chapters),
            "--via",
            "--out",
            str(tmp_path / "scenes"),
        ]
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "дважды" in captured.err
    assert not (tmp_path / "scenes").exists()


def test_plan_missing_chapter(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["plan", "net_takoy", "--chapters", str(tmp_path)])

    captured = capsys.readouterr()
    assert code == 1
    assert "глава не найдена" in captured.err


def test_extract_yaml_cuts_explanation() -> None:
    text = "Вот документ:\n```yaml\n" + GOOD_ANSWER + "```\n\nПояснение: сцены готовы."

    document = extract_yaml(text)

    assert document.startswith("schema_version")
    assert "Пояснение" not in document
    assert yaml.safe_load(document)["schema_version"] == "1.0"


def test_extract_yaml_without_marker_raises() -> None:
    with pytest.raises(AnswerError, match="schema_version"):
        extract_yaml("я не понял задачу")


def test_parse_answer_accepts_json() -> None:
    data = {"schema_version": "1.0", "project": {}}

    assert parse_answer(json.dumps(data)) == data
