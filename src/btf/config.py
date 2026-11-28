"""Конфигурация пайплайна.

Настройки — в `config.yaml` (пути, лимиты, движки), секреты — в `.env`.
Переменные окружения перекрывают YAML, поэтому `DRY_RUN=0` в шелле действует
раньше файла. Путь к конфигу переопределяется `BTF_CONFIG`.

Безопасный дефолт: `DRY_RUN` включён, и пока нет ключа `GOOGLE_API_KEY`,
`effective_dry_run` остаётся True даже при `DRY_RUN=0` — платный вызов Veo
невозможен случайно.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

DEFAULT_CONFIG_FILE = Path("config.yaml")


class PathsSettings(BaseModel):
    """Каталоги пайплайна относительно корня проекта."""

    chapters: Path = Path("chapters")
    scenes: Path = Path("scenes")
    clips: Path = Path("clips")
    build: Path = Path("build")
    reference: Path = Path("examples/reference")


class RenderSettings(BaseModel):
    """Параметры рендера, общие для всех движков."""

    engines: list[str] = Field(default_factory=lambda: ["veo", "remotion", "blender"])
    max_shot_duration_s: int = Field(default=8, ge=1, le=60)
    veo_model: str = "veo-3.1-generate-001"


class BudgetSettings(BaseModel):
    """Лимиты денег: рендер отказывается стартовать при превышении."""

    max_budget_usd: float = Field(default=25.0, ge=0)
    warn_at_percent: int = Field(default=80, ge=1, le=100)


class Settings(BaseSettings):
    """Единая точка чтения настроек: YAML → .env → окружение."""

    model_config = SettingsConfigDict(
        extra="ignore",
        populate_by_name=True,
        env_file=".env",
        env_file_encoding="utf-8",
    )

    project_name: str = "book-to-film"
    dry_run: bool = Field(default=True, alias="DRY_RUN")
    google_api_key: SecretStr | None = Field(default=None, alias="GOOGLE_API_KEY")

    paths: PathsSettings = Field(default_factory=PathsSettings)
    render: RenderSettings = Field(default_factory=RenderSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_file = Path(os.environ.get("BTF_CONFIG", str(DEFAULT_CONFIG_FILE)))
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            YamlConfigSettingsSource(settings_cls, yaml_file=yaml_file),
            file_secret_settings,
        )

    @property
    def effective_dry_run(self) -> bool:
        """True, если платные вызовы запрещены: либо флаг, либо нет ключа."""
        return self.dry_run or self.google_api_key is None

    def require_live_mode(self) -> None:
        """Явная проверка перед платным вызовом."""
        if self.effective_dry_run:
            reason = "DRY_RUN=1" if self.dry_run else "нет GOOGLE_API_KEY"
            raise RuntimeError(f"платный вызов запрещён: {reason}")

    def masked(self) -> dict[str, object]:
        """Настройки для логов: ключ не раскрывается."""
        dump = self.model_dump()
        dump["google_api_key"] = "***" if self.google_api_key else None
        return dump


def load_settings(**overrides: object) -> Settings:
    """Прочитать настройки; overrides нужны тестам и CLI-флагам."""
    return Settings(**overrides)
