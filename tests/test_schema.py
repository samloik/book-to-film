"""Контракт раскадровки: примеры валидируются, нарушения ловятся."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schema" / "scene.schema.json"
EXAMPLES = ROOT / "schema" / "examples"

VALID_EXAMPLES = ["basic.json", "three-engines.json", "with-audio.json"]


def load_example(name: str) -> dict[str, Any]:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize("name", VALID_EXAMPLES)
def test_valid_examples_pass(validator: Draft202012Validator, name: str) -> None:
    errors = list(validator.iter_errors(load_example(name)))

    assert errors == [], [f"{list(e.absolute_path)}: {e.message}" for e in errors]


def test_veo_longer_than_eight_seconds_rejected(validator: Draft202012Validator) -> None:
    errors = list(validator.iter_errors(load_example("invalid-veo-duration.json")))

    assert errors, "шот Veo на 12 секунд обязан не проходить"
    paths = {tuple(e.absolute_path) for e in errors}
    assert any("duration_s" in path for path in paths), paths
    assert any("8" in e.message for e in errors)


def test_unknown_engine_rejected(validator: Draft202012Validator) -> None:
    data = load_example("basic.json")
    data["project"]["chapters"][0]["scenes"][0]["shots"][0]["engine"] = "unity"

    errors = list(validator.iter_errors(data))

    assert errors
    assert any("unity" in e.message or "is not one of" in e.message for e in errors)


def test_unknown_field_rejected(validator: Draft202012Validator) -> None:
    data = load_example("basic.json")
    data["project"]["chapters"][0]["scenes"][0]["shots"][0]["fps"] = 25

    errors = list(validator.iter_errors(data))

    assert errors, "опечатка в имени поля должна ломать валидацию, а не теряться"


def test_rendered_shot_requires_output(validator: Draft202012Validator) -> None:
    data = load_example("basic.json")
    shot = data["project"]["chapters"][0]["scenes"][0]["shots"][0]
    shot["status"] = "rendered"

    errors = list(validator.iter_errors(data))

    assert errors
    messages = " ".join(e.message for e in errors)
    assert "'output'" in messages or "'cost'" in messages
