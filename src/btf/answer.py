"""Разбор ответа модели: YAML без пояснений, заборов и болтовни вокруг."""

from __future__ import annotations

import json
import re

import yaml

FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*$", re.MULTILINE)
START_MARKER = re.compile(r"^schema_version\s*:", re.MULTILINE)
TOP_LEVEL_KEY = re.compile(r"^(?![\s#-])([^:]+):")
ALLOWED_TOP_LEVEL = {"schema_version", "project"}


class AnswerError(ValueError):
    """В ответе нет пригодного документа."""


def strip_fences(text: str) -> str:
    return FENCE.sub("", text)


def _parses(text: str) -> bool:
    try:
        return isinstance(yaml.safe_load(text), dict)
    except yaml.YAMLError:
        return False


def _cut_foreign_keys(lines: list[str]) -> list[str]:
    """Модель дописывает «Пояснение: …» — это валидный YAML, но не наш документ."""
    kept: list[str] = []
    for line in lines:
        match = TOP_LEVEL_KEY.match(line)
        if match and match.group(1).strip() not in ALLOWED_TOP_LEVEL:
            break
        kept.append(line)
    return kept


def _cut_to_valid(lines: list[str]) -> list[str]:
    """Отрезает хвост, из-за которого YAML не разбирается."""
    if _parses("\n".join(lines)):
        return lines
    for index in range(len(lines) - 1, 0, -1):
        if not lines[index].strip() and _parses("\n".join(lines[:index])):
            return lines[:index]
    return lines


def extract_yaml(text: str) -> str:
    """Вырезает документ раскадровки из ответа модели."""
    cleaned = strip_fences(text).strip()
    match = START_MARKER.search(cleaned)
    if not match:
        raise AnswerError("в ответе нет строки schema_version — это не раскадровка")

    lines = cleaned[match.start() :].split("\n")
    lines = _cut_foreign_keys(lines)
    lines = _cut_to_valid(lines)
    return "\n".join(lines).rstrip() + "\n"


def parse_answer(text: str) -> dict:
    """YAML или JSON → словарь раскадровки."""
    cleaned = strip_fences(text).strip()
    if cleaned.startswith("{"):
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            return data
    # Чистый YAML без болтовни вокруг: берём как есть, даже если schema_version
    # не первая строка (dump сортирует ключи).
    try:
        whole = yaml.safe_load(cleaned)
    except yaml.YAMLError:
        whole = None
    if isinstance(whole, dict) and "schema_version" in whole:
        if not set(whole) - ALLOWED_TOP_LEVEL:
            return whole
        # рядом с документом прилипли чужие ключи — отрежем их текстово ниже

    try:
        data = yaml.safe_load(extract_yaml(text))
    except yaml.YAMLError as exc:
        raise AnswerError(f"ответ не разбирается как YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise AnswerError("ответ не похож на объект раскадровки")
    return data
