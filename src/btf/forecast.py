"""Прогноз стоимости книги до рендера: слова → секунды → деньги.

Никаких обращений к API: считаем по объёму текста и допущениям. Допущения
явные и меняются флагами, чтобы прогноз можно было подогнать под свой монтаж.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from btf.models import Storyboard
from btf.pricing import Prices

SECONDS_PER_1000_WORDS = 72.0  # 1000 слов ≈ 1,2 минуты экрана после сжатия
VEO_SHARE = 0.6  # 60 % экранного времени — живая картинка, остальное графика
SHOT_SECONDS = 7.0  # средняя длина шота

SCENARIOS = {
    "veo": ("только Veo", 1.0),
    "hybrid": ("гибрид 60×40", VEO_SHARE),
    "graphics": ("только Remotion и Blender", 0.0),
}


class ForecastError(RuntimeError):
    """Прогноз невозможен: нет каталога глав или он пустой."""


@dataclass
class ChapterForecast:
    id: str
    title: str
    words: int
    seconds: float
    shots: int

    def veo_seconds(self, share: float) -> float:
        return round(self.seconds * share, 1)

    def veo_cost(self, prices: Prices, share: float) -> float:
        return round(self.veo_seconds(share) * prices.veo.with_audio_per_second, 2)


@dataclass
class Forecast:
    chapters: list[ChapterForecast] = field(default_factory=list)
    prices: Prices | None = None
    seconds_per_1000: float = SECONDS_PER_1000_WORDS
    shot_seconds: float = SHOT_SECONDS

    @property
    def words(self) -> int:
        return sum(chapter.words for chapter in self.chapters)

    @property
    def seconds(self) -> float:
        return round(sum(chapter.seconds for chapter in self.chapters), 1)

    def scenario_total(self, share: float) -> dict[str, float]:
        prices = self.prices
        if prices is None:
            raise ForecastError("в прогнозе нет каталога цен")
        veo_seconds = round(self.seconds * share, 1)
        render = round(veo_seconds * prices.veo.with_audio_per_second, 2)
        llm = round(len(self.chapters) * prices.llm_per_chapter, 2)
        return {
            "veo_seconds": veo_seconds,
            "render_usd": render,
            "llm_usd": llm,
            "total_usd": round(render + llm, 2),
            "shots": round(self.seconds / self.shot_seconds) if self.shot_seconds else 0,
        }


def load_book(chapters_dir: Path) -> dict[str, Any]:
    manifest = chapters_dir / "book.json"
    if not manifest.exists():
        raise ForecastError(f"нет {manifest} — сначала btf import")
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ForecastError(f"{manifest} не разбирается: {exc}") from exc
    if not payload.get("chapters"):
        raise ForecastError(f"в {manifest} нет глав")
    return payload


def forecast_book(
    book: dict[str, Any],
    prices: Prices,
    seconds_per_1000: float = SECONDS_PER_1000_WORDS,
    shot_seconds: float = SHOT_SECONDS,
) -> Forecast:
    result = Forecast(prices=prices, seconds_per_1000=seconds_per_1000, shot_seconds=shot_seconds)
    for item in book.get("chapters", []):
        words = int(item.get("words") or 0)
        seconds = round(words / 1000 * seconds_per_1000, 1)
        result.chapters.append(
            ChapterForecast(
                id=str(item.get("id", "")),
                title=str(item.get("title", "")),
                words=words,
                seconds=seconds,
                shots=round(seconds / shot_seconds) if shot_seconds else 0,
            )
        )
    return result


def compare_with_scene(forecast: Forecast, scenes_dir: Path) -> dict[str, Any] | None:
    """Сверка прогноза первой главы с фактической раскадровкой, если она есть."""
    if not forecast.chapters:
        return None
    first = forecast.chapters[0]
    scene_file = scenes_dir / f"{first.id}.yaml"
    if not scene_file.exists():
        return None
    from btf.schema import read_document

    board = Storyboard.model_validate(read_document(scene_file))
    actual_seconds = round(sum(shot.duration_s for shot in board.project.shots), 1)
    return {
        "chapter_id": first.id,
        "predicted_seconds": first.seconds,
        "actual_seconds": actual_seconds,
        "delta_seconds": round(actual_seconds - first.seconds, 1),
        "delta_pct": round((actual_seconds - first.seconds) * 100 / first.seconds, 1)
        if first.seconds
        else 0.0,
        "predicted_shots": first.shots,
        "actual_shots": len(board.project.shots),
    }


def render_report(forecast: Forecast, comparison: dict[str, Any] | None = None) -> str:
    prices = forecast.prices
    if prices is None:
        raise ForecastError("в прогнозе нет каталога цен")

    lines = [
        "# Прогноз стоимости экранизации",
        "",
        f"Цены: `{prices.checked_at}` ({prices.source})",
        f"Допущения: {forecast.seconds_per_1000:g} с экрана на 1000 слов, "
        f"средний шот {forecast.shot_seconds:g} с.",
        "",
        f"Глав: {len(forecast.chapters)}, слов: {forecast.words}, "
        f"{forecast.seconds:.0f} с экрана ({forecast.seconds / 60:.1f} мин).",
        "",
        "## По главам",
        "",
        "| глава | слов | секунд | шотов | Veo 60 % |",
        "|---|---|---|---|---|",
    ]
    for chapter in forecast.chapters:
        lines.append(
            f"| {chapter.title or chapter.id} | {chapter.words} | {chapter.seconds:.0f} | "
            f"{chapter.shots} | {chapter.veo_cost(prices, VEO_SHARE):.2f} $ |"
        )

    lines += [
        "",
        "## Сценарии",
        "",
        "| сценарий | шотов | секунд Veo | деньги |",
        "|---|---|---|---|",
    ]
    for label, share in SCENARIOS.values():
        totals = forecast.scenario_total(share)
        lines.append(
            f"| {label} | {totals['shots']} | {totals['veo_seconds']:.0f} | "
            f"{totals['total_usd']:.2f} $ |"
        )

    if comparison:
        lines += [
            "",
            "## Сверка с раскадровкой первой главы",
            "",
            f"Прогноз: {comparison['predicted_seconds']:.0f} с / "
            f"{comparison['predicted_shots']} шотов. "
            f"Факт: {comparison['actual_seconds']:.0f} с / "
            f"{comparison['actual_shots']} шотов. "
            f"Разница: {comparison['delta_seconds']:+.0f} с ({comparison['delta_pct']:+.1f} %).",
        ]

    lines += [
        "",
        "> Прогноз — это оценка по объёму текста, а не обещание. Пессимистичный запас "
        "на перегенерации: ×1,5.",
        "",
    ]
    return "\n".join(lines)
