"""CLI validate и модели: понятные ошибки, правильные коды возврата."""

import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from btf.cli import main
from btf.models import Shot, Storyboard

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "schema" / "examples"


@pytest.fixture(autouse=True)
def in_project_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Схема ищется вверх от cwd — фиксируем корень проекта."""
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("BTF_SCHEMA", raising=False)


def test_valid_file_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["validate", str(EXAMPLES / "basic.json")])

    captured = capsys.readouterr()
    assert code == 0
    assert "OK" in captured.out
    assert "шотов 1" in captured.out


def test_invalid_file_exits_one_with_field_path(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["validate", str(EXAMPLES / "invalid-veo-duration.json")])

    captured = capsys.readouterr()
    assert code == 1
    assert "invalid-veo-duration.json" in captured.err
    assert "duration_s" in captured.err
    assert "8" in captured.err


def test_directory_checks_every_file(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["validate", str(EXAMPLES), "--quiet"])

    captured = capsys.readouterr()
    assert code == 1  # в каталоге лежит негативный кейс
    assert "провалено 1 из 4" in captured.err


def test_broken_json_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{ не json", encoding="utf-8")

    code = main(["validate", str(broken)])

    captured = capsys.readouterr()
    assert code == 1
    assert "невалидный документ" in captured.err


def test_missing_path_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["validate", str(tmp_path / "нет-такого.json")])

    captured = capsys.readouterr()
    assert code == 1
    assert "нет такого файла" in captured.err


def test_yaml_storyboard_validates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Раскадровки живут в YAML — валидатор обязан их читать."""
    data = json.loads((EXAMPLES / "basic.json").read_text(encoding="utf-8"))
    target = tmp_path / "glava_01.yaml"
    target.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    code = main(["validate", str(target)])

    captured = capsys.readouterr()
    assert code == 0
    assert "OK" in captured.out


def test_broken_yaml_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("project: [не закрыт\n", encoding="utf-8")

    code = main(["validate", str(broken)])

    captured = capsys.readouterr()
    assert code == 1
    assert "невалидный документ" in captured.err


def test_unknown_field_caught_by_models() -> None:
    data = json.loads((EXAMPLES / "basic.json").read_text(encoding="utf-8"))
    data["project"]["chapters"][0]["scenes"][0]["shots"][0]["fps"] = 25

    with pytest.raises(ValidationError):
        Storyboard.model_validate(data)


def test_veo_duration_rule_in_models() -> None:
    with pytest.raises(ValidationError, match="Veo принимает не больше 8"):
        Shot(
            id="sh_test",
            order=1,
            beat="проверка",
            engine="veo",
            duration_s=12,
            prompt="test",
            status="planned",
        )


def test_rendered_requires_output_in_models() -> None:
    with pytest.raises(ValidationError, match="rendered требует output и cost"):
        Shot(
            id="sh_test",
            order=1,
            beat="проверка",
            engine="remotion",
            duration_s=4,
            prompt="test",
            status="rendered",
        )


def test_duration_helpers() -> None:
    board = Storyboard.model_validate(
        json.loads((EXAMPLES / "three-engines.json").read_text(encoding="utf-8"))
    )

    assert board.project.duration_by_engine() == {"veo": 6.0, "remotion": 4.0, "blender": 7.0}
    assert board.project.chapters[0].scenes[0].total_duration_s == 17.0
