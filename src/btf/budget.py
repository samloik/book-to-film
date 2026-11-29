"""Бюджет: предохранитель перед платным рендером и журнал фактических трат.

Предохранитель работает на смете, а не на надежде: если ожидаемая сумма
превышает `max_budget_usd` из config.yaml, рендер не стартует.

Журнал трат — простой список записей в JSON. В него пишет рендер после
каждого платного вызова; отчёт сравнивает план со фактом.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from btf.config import Settings
from btf.pricing import Estimate

DEFAULT_LEDGER = Path("build/spend.json")
DEFAULT_ACTUAL_REPORT = Path("build/cost-actual.json")


class BudgetError(RuntimeError):
    """Трата не разрешена: лимит превышен."""


@dataclass
class SpendEntry:
    timestamp: str
    shot_id: str
    engine: str
    seconds: float
    usd: float
    source: str = "manual"

    def as_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "shot_id": self.shot_id,
            "engine": self.engine,
            "seconds": round(self.seconds, 2),
            "usd": round(self.usd, 2),
            "source": self.source,
        }


@dataclass
class Ledger:
    entries: list[SpendEntry] = field(default_factory=list)

    @property
    def total_usd(self) -> float:
        return round(sum(entry.usd for entry in self.entries), 2)

    def by_engine(self) -> dict[str, dict[str, float]]:
        totals: dict[str, dict[str, float]] = {}
        for entry in self.entries:
            bucket = totals.setdefault(entry.engine, {"shots": 0, "seconds": 0.0, "usd": 0.0})
            bucket["shots"] += 1
            bucket["seconds"] += entry.seconds
            bucket["usd"] = round(bucket["usd"] + entry.usd, 2)
        return totals


def check_budget(estimate: Estimate, settings: Settings) -> dict[str, Any]:
    """Проверка сметы против лимита. Бросает BudgetError, если тратить нельзя."""
    limit = settings.budget.max_budget_usd
    expected = estimate.expected_usd
    pessimistic = estimate.pessimistic_usd
    warn_at = limit * settings.budget.warn_at_percent / 100

    verdict = {
        "limit_usd": limit,
        "expected_usd": expected,
        "pessimistic_usd": pessimistic,
        "warn_at_usd": round(warn_at, 2),
        "allowed": expected <= limit,
        "warning": expected >= warn_at,
    }
    if expected > limit:
        raise BudgetError(
            f"смета {expected:.2f} $ превышает лимит {limit:.2f} $ "
            f"(запас {pessimistic:.2f} $). Рендер не запущен."
        )
    return verdict


def load_ledger(path: Path = DEFAULT_LEDGER) -> Ledger:
    if not path.exists():
        return Ledger()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return Ledger()
    entries = [SpendEntry(**item) for item in raw.get("entries", [])]
    return Ledger(entries=entries)


def record_spend(
    path: Path,
    shot_id: str,
    engine: str,
    seconds: float,
    usd: float,
    source: str = "manual",
) -> Ledger:
    ledger = load_ledger(path)
    ledger.entries.append(
        SpendEntry(
            timestamp=datetime.now(UTC).isoformat(timespec="seconds"),
            shot_id=shot_id,
            engine=engine,
            seconds=seconds,
            usd=usd,
            source=source,
        )
    )
    save_ledger(ledger, path)
    return ledger


def save_ledger(ledger: Ledger, path: Path = DEFAULT_LEDGER) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"entries": [entry.as_dict() for entry in ledger.entries]},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def compare_plan_and_actual(
    estimate: Estimate,
    ledger: Ledger,
) -> dict[str, Any]:
    """План по смете против фактических трат из журнала."""
    actual = ledger.by_engine()
    lines: dict[str, dict[str, Any]] = {}
    for engine, line in estimate.lines.items():
        fact = actual.get(engine, {"shots": 0, "seconds": 0.0, "usd": 0.0})
        lines[engine] = {
            "plan_shots": line.shots,
            "actual_shots": fact["shots"],
            "plan_seconds": round(line.seconds, 2),
            "actual_seconds": round(fact["seconds"], 2),
            "plan_usd": round(line.usd, 2),
            "actual_usd": round(fact["usd"], 2),
            "delta_usd": round(fact["usd"] - line.usd, 2),
        }

    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "plan_usd": estimate.expected_usd,
        "actual_usd": ledger.total_usd,
        "delta_usd": round(ledger.total_usd - estimate.expected_usd, 2),
        "llm_usd": estimate.llm_usd,
        "engines": lines,
        "spend_entries": len(ledger.entries),
    }


def write_actual_report(report: dict[str, Any], path: Path = DEFAULT_ACTUAL_REPORT) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
