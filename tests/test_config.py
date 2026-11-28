"""Настройки и защита от платных вызовов без ключа."""

from pathlib import Path

import pytest

from btf.config import Settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Тесты не должны зависеть от реального окружения и .env разработчика."""
    for name in ("DRY_RUN", "GOOGLE_API_KEY", "BTF_CONFIG"):
        monkeypatch.delenv(name, raising=False)


def make(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_defaults_are_safe() -> None:
    settings = make()

    assert settings.dry_run is True
    assert settings.google_api_key is None
    assert settings.effective_dry_run is True


def test_yaml_carries_pipeline_params() -> None:
    settings = make()

    assert settings.paths.scenes == Path("scenes")
    assert settings.render.max_shot_duration_s == 8
    assert "veo" in settings.render.engines
    assert settings.render.veo_model.startswith("veo-3.1")
    assert settings.budget.max_budget_usd == 25.0
    assert settings.budget.warn_at_percent == 80


def test_env_overrides_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key-not-real")

    settings = make()

    assert settings.dry_run is False
    assert settings.effective_dry_run is False
    settings.require_live_mode()  # не должно бросить


def test_without_key_dry_run_stays_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """DRY_RUN=0 без ключа всё равно не даёт тратить деньги."""
    monkeypatch.setenv("DRY_RUN", "0")

    settings = make()

    assert settings.dry_run is False
    assert settings.effective_dry_run is True
    with pytest.raises(RuntimeError, match="GOOGLE_API_KEY"):
        settings.require_live_mode()


def test_key_is_masked_in_dump() -> None:
    settings = make(GOOGLE_API_KEY="super-secret")

    dump = settings.masked()

    assert dump["google_api_key"] == "***"
    assert "super-secret" not in str(dump)


def test_custom_config_path(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    custom = tmp_path / "other.yaml"
    custom.write_text("budget:\n  max_budget_usd: 3.5\n", encoding="utf-8")
    monkeypatch.setenv("BTF_CONFIG", str(custom))

    settings = make()

    assert settings.budget.max_budget_usd == 3.5
    assert settings.budget.warn_at_percent == 80  # дефолт модели сохранён
