"""Рендер шотов. Пока только заглушки: цветной клип с номером шота и тишиной.

Заглушка нужна, чтобы вся цепочка (раскадровка → клипы → сборка) проверялась
без денег, сети и GPU. Живой рендер подключается отдельно и обязан пройти
бюджетный предохранитель.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from btf.models import Shot, Storyboard
from btf.pricing import Prices

COLORS = {
    "veo": "0x2f4f7d",  # синий: живая картинка
    "remotion": "0x7a5a1e",  # янтарный: титры и графика
    "blender": "0x3f6b46",  # зелёный: 3D
}
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SIZE = "640x360"
FPS = 24


class RenderError(RuntimeError):
    """Рендер невозможен: нет ffmpeg, битый шот, запрещённый режим."""


@dataclass
class ShotResult:
    shot_id: str
    engine: str
    duration_s: float
    path: Path | None
    status: str
    seconds_taken: float = 0.0
    error: str | None = None


@dataclass
class RenderSummary:
    results: list[ShotResult] = field(default_factory=list)
    started_at: float = field(default_factory=time.monotonic)

    @property
    def rendered(self) -> list[ShotResult]:
        return [item for item in self.results if item.status == "rendered"]

    @property
    def failed(self) -> list[ShotResult]:
        return [item for item in self.results if item.status == "failed"]

    @property
    def elapsed(self) -> float:
        return round(time.monotonic() - self.started_at, 2)

    @property
    def total_seconds(self) -> float:
        return round(sum(item.duration_s for item in self.rendered), 1)


def ffmpeg_binary() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        raise RenderError("ffmpeg не найден в PATH")
    return binary


def frame_duration(duration_s: float) -> tuple[int, float]:
    """Длительность, кратная кадру: иначе ошибка копится с каждым клипом."""
    frames = max(1, round(duration_s * FPS))
    return frames, frames / FPS


def placeholder_command(shot: Shot, target: Path) -> list[str]:
    """Команда ffmpeg: цветной фон, подпись с id и движком, тишина нужной длины."""
    color = COLORS.get(shot.engine, "0x444444")
    frames, exact = frame_duration(shot.duration_s)
    label = f"{shot.id}  {shot.engine}  {shot.duration_s:g}s"
    drawtext = (
        f"drawtext=fontfile={FONT}:text='{label}':fontcolor=white:fontsize=22:"
        "x=(w-text_w)/2:y=(h-text_h)/2:box=1:boxcolor=black@0.35:boxborderw=10"
    )
    return [
        ffmpeg_binary(),
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s={SIZE}:r={FPS}:d={exact:g}",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo",
        "-frames:v",
        str(frames),
        "-t",
        f"{exact:g}",
        "-vf",
        drawtext,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        str(target),
    ]


def render_shot(shot: Shot, clips_dir: Path, dry_run: bool = True) -> ShotResult:
    if not dry_run:
        raise RenderError(
            "живой рендер ещё не подключён: доступны только заглушки (DRY_RUN=1)"
        )

    clips_dir.mkdir(parents=True, exist_ok=True)
    target = clips_dir / f"{shot.id}.mp4"
    started = time.monotonic()

    completed = subprocess.run(  # noqa: S603 - команда собрана из своих аргументов
        placeholder_command(shot, target),
        capture_output=True,
        text=True,
        check=False,
    )
    taken = round(time.monotonic() - started, 2)

    if completed.returncode != 0 or not target.exists():
        return ShotResult(
            shot_id=shot.id,
            engine=shot.engine,
            duration_s=shot.duration_s,
            path=None,
            status="failed",
            seconds_taken=taken,
            error=(completed.stderr or "файл не создан").strip()[:300],
        )

    return ShotResult(
        shot_id=shot.id,
        engine=shot.engine,
        duration_s=shot.duration_s,
        path=target,
        status="rendered",
        seconds_taken=taken,
    )


def apply_results(board: Storyboard, results: list[ShotResult], prices: Prices) -> dict:
    """Переносит статусы в раскадровку: rendered получает output и cost."""
    by_id = {item.shot_id: item for item in results}
    # exclude_none: схема не принимает null в необязательных полях
    data = board.model_dump(mode="json", exclude_none=True)

    for chapter in data["project"]["chapters"]:
        for scene in chapter["scenes"]:
            for shot in scene["shots"]:
                result = by_id.get(shot["id"])
                if result is None:
                    continue
                if result.status == "rendered":
                    shot["status"] = "rendered"
                    shot["output"] = {"path": f"clips/{result.path.name}"}
                    estimated = (
                        round(result.duration_s * prices.veo.with_audio_per_second, 2)
                        if result.engine == "veo"
                        else 0.0
                    )
                    shot["cost"] = {"estimated_usd": estimated, "actual_usd": 0.0}
                    shot["notes"] = "заглушка: цветной клип, деньги не тратились"
                else:
                    shot["status"] = "failed"
                    shot["notes"] = f"рендер не удался: {result.error}"
    return data


def render_board(
    board: Storyboard,
    clips_dir: Path,
    prices: Prices,
    limit: int | None = None,
    dry_run: bool = True,
) -> RenderSummary:
    summary = RenderSummary()
    shots = board.project.shots
    if limit is not None:
        shots = shots[:limit]
    for shot in shots:
        summary.results.append(render_shot(shot, clips_dir, dry_run=dry_run))
    return summary
