"""Типизированное представление раскадровки.

Схема в `schema/scene.schema.json` — контракт для внешних файлов,
модели здесь — рабочее представление для кода: доступ по атрибутам,
те же ограничения, ошибки на русском.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SLUG = r"^[a-z0-9][a-z0-9_-]{1,63}$"

Engine = Literal["veo", "remotion", "blender"]
Status = Literal["draft", "planned", "rendered", "failed", "skipped"]
AudioMode = Literal["none", "dialogue", "sfx", "music", "mixed"]

MAX_VEO_DURATION_S = 8
MAX_ANY_DURATION_S = 60
MAX_REFS = 3


class StrictModel(BaseModel):
    """Лишние поля — ошибка, а не тихий пропуск: так ловятся опечатки."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=True)


class Book(StrictModel):
    title: str = Field(min_length=1)
    author: str | None = None
    language: str | None = Field(default=None, pattern=r"^[a-z]{2}$")


class Ref(StrictModel):
    kind: Literal["image", "audio", "video"]
    uri: str = Field(min_length=1)
    note: str | None = None


class Audio(StrictModel):
    mode: AudioMode
    text: str | None = None
    voice: str | None = None


class Cost(StrictModel):
    estimated_usd: float = Field(ge=0)
    actual_usd: float | None = Field(default=None, ge=0)


class Output(StrictModel):
    path: str = Field(min_length=1)
    checksum: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    rendered_at: datetime | None = None


class Shot(StrictModel):
    id: str = Field(pattern=SLUG)
    order: int = Field(ge=1)
    beat: str = Field(min_length=1, max_length=200)
    engine: Engine
    duration_s: float = Field(gt=0, le=MAX_ANY_DURATION_S)
    prompt: str = Field(min_length=1)
    negative_prompt: str | None = None
    refs: list[Ref] = Field(default_factory=list, max_length=MAX_REFS)
    audio: Audio | None = None
    status: Status
    cost: Cost | None = None
    output: Output | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _contract_rules(self) -> Shot:
        if self.engine == "veo" and self.duration_s > MAX_VEO_DURATION_S:
            raise ValueError(
                f"шот {self.id}: Veo принимает не больше {MAX_VEO_DURATION_S} с, "
                f"указано {self.duration_s}"
            )
        if self.status == "rendered" and (self.output is None or self.cost is None):
            raise ValueError(f"шот {self.id}: статус rendered требует output и cost")
        return self


class Scene(StrictModel):
    id: str = Field(pattern=SLUG)
    order: int = Field(ge=1)
    title: str = Field(min_length=1)
    location: str | None = None
    time_of_day: Literal["dawn", "morning", "day", "evening", "night", "unspecified"] | None = None
    synopsis: str | None = None
    shots: list[Shot] = Field(min_length=1)

    @property
    def total_duration_s(self) -> float:
        return sum(shot.duration_s for shot in self.shots)


class Chapter(StrictModel):
    id: str = Field(pattern=SLUG)
    number: int = Field(ge=1)
    title: str = Field(min_length=1)
    source_file: str | None = None
    scenes: list[Scene] = Field(min_length=1)

    @property
    def shots(self) -> list[Shot]:
        return [shot for scene in self.scenes for shot in scene.shots]


class Project(StrictModel):
    id: str = Field(pattern=SLUG)
    title: str = Field(min_length=1)
    book: Book
    chapters: list[Chapter] = Field(min_length=1)

    @property
    def shots(self) -> list[Shot]:
        return [shot for chapter in self.chapters for shot in chapter.shots]

    def duration_by_engine(self) -> dict[str, float]:
        totals: dict[str, float] = {}
        for shot in self.shots:
            totals[shot.engine] = round(totals.get(shot.engine, 0.0) + shot.duration_s, 3)
        return totals


class Storyboard(StrictModel):
    """Корень файла раскадровки: версия схемы + проект."""

    schema_version: Literal["1.0"]
    project: Project
