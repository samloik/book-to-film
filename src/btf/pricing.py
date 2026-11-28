"""Стоимость рендера: цены из prices.yaml, расчёт по раскадровке.

В коде нет ни одной ставки — только чтение каталога цен. Если цены нет или она
помечена null, движок считается «не оценён» и это видно в отчёте, а не тихо
превращается в ноль.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from btf.models import Shot, Storyboard

PRICES_FILENAME = "prices.yaml"


class PricesError(RuntimeError):
    """Каталог цен не найден или не разбирается."""


@dataclass(frozen=True)
class VeoPrices:
    with_audio_per_second: float
    without_audio_per_second: float
    four_k_with_audio_per_second: float

    def rate(self, duration_s: float) -> float:
        return round(duration_s * self.with_audio_per_second, 4)


@dataclass(frozen=True)
class Prices:
    veo: VeoPrices
    remotion_local: float
    blender_local: float
    llm_per_chapter: float
    currency: str
    checked_at: str
    source: str

    def rate_for(self, shot: Shot) -> float | None:
        """Ставка за секунду для движка шота; None — цена не задана."""
        if shot.engine == "veo":
            return self.veo.with_audio_per_second
        if shot.engine == "remotion":
            return self.remotion_local
        if shot.engine == "blender":
            return self.blender_local
        return None


@dataclass
class LineItem:
    engine: str
    shots: int = 0
    seconds: float = 0.0
    usd: float = 0.0
    priced: bool = True


@dataclass
class Estimate:
    lines: dict[str, LineItem] = field(default_factory=dict)
    llm_chapters: int = 0
    llm_usd: float = 0.0
    currency: str = "USD"
    retry_factor: float = 1.0

    @property
    def render_usd(self) -> float:
        return round(sum(line.usd for line in self.lines.values()), 2)

    @property
    def total_usd(self) -> float:
        return round(self.render_usd + self.llm_usd, 2)

    @property
    def expected_usd(self) -> float:
        return self.total_usd

    @property
    def pessimistic_usd(self) -> float:
        return round(self.render_usd * self.retry_factor + self.llm_usd, 2)

    @property
    def unpriced(self) -> list[str]:
        return [engine for engine, line in self.lines.items() if not line.priced]

    def as_dict(self) -> dict[str, Any]:
        return {
            "currency": self.currency,
            "lines": {
                engine: {
                    "shots": line.shots,
                    "seconds": round(line.seconds, 2),
                    "usd": round(line.usd, 2),
                    "priced": line.priced,
                }
                for engine, line in self.lines.items()
            },
            "llm_chapters": self.llm_chapters,
            "llm_usd": round(self.llm_usd, 2),
            "render_usd": self.render_usd,
            "expected_usd": self.expected_usd,
            "pessimistic_usd": self.pessimistic_usd,
            "retry_factor": self.retry_factor,
            "unpriced_engines": self.unpriced,
        }


def find_prices(start: Path | None = None) -> Path:
    override = os.environ.get("BTF_PRICES")
    if override:
        path = Path(override).expanduser()
        if not path.exists():
            raise PricesError(f"BTF_PRICES указывает на несуществующий файл: {path}")
        return path
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        path = candidate / PRICES_FILENAME
        if path.exists():
            return path
    raise PricesError(f"не нашёл {PRICES_FILENAME} ни в {current}, ни выше")


def load_prices(path: Path | None = None) -> Prices:
    prices_path = path or find_prices()
    try:
        raw = yaml.safe_load(prices_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise PricesError(f"{prices_path} не разбирается: {exc}") from exc

    veo_raw = raw.get("veo") or {}
    meta = raw.get("meta") or {}
    try:
        veo = VeoPrices(
            with_audio_per_second=float(veo_raw["with_audio_per_second"]),
            without_audio_per_second=float(veo_raw["without_audio_per_second"]),
            four_k_with_audio_per_second=float(veo_raw["four_k_with_audio_per_second"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PricesError(f"в {prices_path} нет полного блока veo: {exc}") from exc

    remotion = (raw.get("remotion") or {}).get("local_per_second")
    blender = (raw.get("blender") or {}).get("local_per_second")
    llm = (raw.get("llm") or {}).get("per_chapter_usd")

    return Prices(
        veo=veo,
        remotion_local=float(remotion) if remotion is not None else None,  # type: ignore[arg-type]
        blender_local=float(blender) if blender is not None else None,  # type: ignore[arg-type]
        llm_per_chapter=float(llm) if llm is not None else 0.0,
        currency=str(meta.get("currency", "USD")),
        checked_at=str(meta.get("checked_at", "")),
        source=str(meta.get("source", "")),
    )


def estimate(
    board: Storyboard,
    prices: Prices,
    retry_factor: float = 1.5,
    with_llm: bool = True,
) -> Estimate:
    """Смета по раскадровке: по движкам, плюс проход моделью по главам."""
    result = Estimate(currency=prices.currency, retry_factor=retry_factor)
    for shot in board.project.shots:
        line = result.lines.setdefault(shot.engine, LineItem(engine=shot.engine))
        line.shots += 1
        line.seconds += shot.duration_s
        rate = prices.rate_for(shot)
        if rate is None:
            line.priced = False
            continue
        line.usd += shot.duration_s * rate

    if with_llm:
        result.llm_chapters = len(board.project.chapters)
        result.llm_usd = round(result.llm_chapters * prices.llm_per_chapter, 2)
    return result


def format_estimate(estimate_: Estimate) -> str:
    """Таблица для терминала: движок, шоты, секунды, деньги."""
    rows = ["движок     шоты  секунды      сумма"]
    for engine in ("veo", "remotion", "blender"):
        line = estimate_.lines.get(engine)
        if line is None:
            continue
        money = f"{line.usd:9.2f} $"
        if not line.priced:
            money = "   не оценён"
        rows.append(f"{engine:10} {line.shots:5} {line.seconds:8.1f} {money}")
    if estimate_.llm_chapters:
        rows.append(
            f"{'модель':10} {estimate_.llm_chapters:5} {'—':>8} {estimate_.llm_usd:9.2f} $"
        )
    rows.append("-" * 36)
    rows.append(f"{'итого':10} {'':5} {'':>8} {estimate_.expected_usd:9.2f} $")
    rows.append(
        f"{'запас':10} ×{estimate_.retry_factor:<4} {'':>8} {estimate_.pessimistic_usd:9.2f} $"
    )
    if estimate_.unpriced:
        rows.append(f"внимание: нет цены для {', '.join(estimate_.unpriced)}")
    return "\n".join(rows)
