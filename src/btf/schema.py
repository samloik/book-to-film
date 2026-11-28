"""Работа со схемой: поиск файла, валидация, читаемые сообщения об ошибках."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, ValidationError

SCHEMA_RELATIVE = Path("schema") / "scene.schema.json"


class SchemaNotFound(RuntimeError):
    """Схема не найдена: поднимаемся от текущего каталога к корню проекта."""


def find_schema(start: Path | None = None) -> Path:
    """Путь к схеме: BTF_SCHEMA → вверх по дереву от start/cwd."""
    override = os.environ.get("BTF_SCHEMA")
    if override:
        path = Path(override).expanduser()
        if not path.exists():
            raise SchemaNotFound(f"BTF_SCHEMA указывает на несуществующий файл: {path}")
        return path

    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        path = candidate / SCHEMA_RELATIVE
        if path.exists():
            return path
    raise SchemaNotFound(f"не нашёл {SCHEMA_RELATIVE} ни в {current}, ни выше")


def load_schema(path: Path | None = None) -> dict[str, Any]:
    schema_path = path or find_schema()
    return json.loads(schema_path.read_text(encoding="utf-8"))


def make_validator(schema: dict[str, Any] | None = None) -> Draft202012Validator:
    return Draft202012Validator(schema if schema is not None else load_schema())


def iter_candidates(path: Path) -> Iterator[Path]:
    """Файл — как есть, каталог — все *.json/*.yaml/*.yml рекурсивно, по алфавиту."""
    if path.is_file():
        yield path
        return
    if path.is_dir():
        patterns = ("*.json", "*.yaml", "*.yml")
        files: list[Path] = []
        for pattern in patterns:
            files.extend(path.rglob(pattern))
        yield from sorted(files)
        return
    raise FileNotFoundError(f"нет такого файла или каталога: {path}")


def json_path(error: ValidationError) -> str:
    """'project.chapters[0].scenes[0].shots[1].duration_s' — путь до поля."""
    parts: list[str] = []
    for item in error.absolute_path:
        if isinstance(item, int):
            parts.append(f"[{item}]")
        elif parts:
            parts.append(f".{item}")
        else:
            parts.append(str(item))
    return "".join(parts) or "(корень)"


def describe(error: ValidationError) -> str:
    return f"{json_path(error)}: {error.message}"


def validate_document(
    data: Any, validator: Draft202012Validator
) -> list[ValidationError]:
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    return errors


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_document(path: Path) -> Any:
    """JSON или YAML: раскадровки хранятся в YAML, примеры схемы — в JSON."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        return yaml.safe_load(text)
    return json.loads(text)
