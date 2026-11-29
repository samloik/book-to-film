"""Бюджет: лимит блокирует траты, журнал считает факт, отчёт сравнивает с планом."""

import json
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.budget import (
    BudgetError,
    compare_plan_and_actual,
    load_ledger,
    record_spend,
    write_actual_report,
)
from btf.config import Settings
from btf.models import Storyboard
from btf.pricing import estimate, load_prices

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "examples" / "reference" / "steklyannyy_sad.yaml"


def reference_board() -> Storyboard:
    return Storyboard.model_validate(yaml.safe_load(REFERENCE.read_text(encoding="utf-8")))


def settings_with_limit(limit: float, warn: int = 80) -> Settings:
    return Settings(_env_file=None, budget={"max_budget_usd": limit, "warn_at_percent": warn})


def test_zero_limit_blocks_veo_render() -> None:
    estimate_ = estimate(reference_board(), load_prices())

    from btf.budget import check_budget

    with pytest.raises(BudgetError, match="Рендер не запущен"):
        check_budget(estimate_, settings_with_limit(0))


def test_limit_above_estimate_allows_render() -> None:
    from btf.budget import check_budget

    estimate_ = estimate(reference_board(), load_prices())
    verdict = check_budget(estimate_, settings_with_limit(100))

    assert verdict["allowed"] is True
    assert verdict["warning"] is False


def test_warning_near_limit() -> None:
    from btf.budget import check_budget

    # смета эталона ≈ 20,04 $: лимит 21 $ при пороге 80 % даёт предупреждение
    estimate_ = estimate(reference_board(), load_prices())
    verdict = check_budget(estimate_, settings_with_limit(21))

    assert verdict["allowed"] is True
    assert verdict["warning"] is True


def test_ledger_records_and_totals(tmp_path: Path) -> None:
    ledger_path = tmp_path / "spend.json"

    record_spend(ledger_path, "sh_01", "veo", 8, 3.20)
    ledger = record_spend(ledger_path, "sh_02", "veo", 6, 2.40)

    assert ledger.total_usd == pytest.approx(5.60)
    assert len(ledger.entries) == 2
    assert ledger.by_engine()["veo"]["seconds"] == pytest.approx(14.0)
    on_disk = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert len(on_disk["entries"]) == 2


def test_missing_ledger_is_empty(tmp_path: Path) -> None:
    assert load_ledger(tmp_path / "нет.json").total_usd == 0.0


def test_report_compares_plan_and_actual(tmp_path: Path) -> None:
    estimate_ = estimate(reference_board(), load_prices())
    ledger_path = tmp_path / "spend.json"
    record_spend(ledger_path, "sh_01_01_dom_wide", "veo", 8, 3.20)
    record_spend(ledger_path, "sh_01_02_dver", "veo", 6, 2.40)

    report = compare_plan_and_actual(estimate_, load_ledger(ledger_path))

    assert report["plan_usd"] == pytest.approx(20.04)
    assert report["actual_usd"] == pytest.approx(5.60)
    assert report["delta_usd"] == pytest.approx(-14.44)
    assert report["engines"]["veo"]["plan_shots"] == 7
    assert report["engines"]["veo"]["actual_shots"] == 2

    out = tmp_path / "cost-actual.json"
    write_actual_report(report, out)
    assert json.loads(out.read_text(encoding="utf-8"))["actual_usd"] == pytest.approx(5.60)


def test_cli_budget_check_over_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("budget:\n  max_budget_usd: 0\n", encoding="utf-8")
    monkeypatch.setenv("BTF_CONFIG", str(config))

    code = cli.main(["budget", "check", str(REFERENCE)])

    captured = capsys.readouterr()
    assert code == 1
    assert "отказ" in captured.err
    assert "лимит" in captured.err


def test_cli_budget_check_within_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("budget:\n  max_budget_usd: 100\n", encoding="utf-8")
    monkeypatch.setenv("BTF_CONFIG", str(config))

    code = cli.main(["budget", "check", str(REFERENCE)])

    captured = capsys.readouterr()
    assert code == 0
    assert "в пределах лимита" in captured.out


def test_cli_budget_record_and_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = tmp_path / "spend.json"
    out = tmp_path / "cost-actual.json"

    code = cli.main(
        ["budget", "record", "--shot", "sh_x", "--seconds", "8", "--ledger", str(ledger)]
    )
    assert code == 0
    assert "3.20 $" in capsys.readouterr().out

    code = cli.main(
        [
            "budget",
            "report",
            str(REFERENCE),
            "--ledger",
            str(ledger),
            "--out",
            str(out),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "план 20.04 $" in captured.out
    assert "факт 3.20 $" in captured.out
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["actual_usd"] == pytest.approx(3.20)
