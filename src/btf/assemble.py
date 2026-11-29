"""Сборка фильма из клипов: склейка по порядку раскадровки, титры, звук.

Клипы берутся из `output.path` шота, а если его нет — из `clips/<shot_id>.mp4`.
Сборка не выдумывает недостающее: пока хоть один клип отсутствует, файл не
считается готовым, а отчёт перечисляет пропуски.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from btf.models import Storyboard

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
TOLERANCE_S = 0.2  # допустимое расхождение между материалом и фильмом
SUBTITLE_FONT_SHARE = 0.065  # высота шрифта как доля высоты кадра
SUBTITLE_MARGIN_SHARE = 0.09  # отступ снизу как доля высоты


def subtitle_style(height: int) -> str:
    """Шрифт и отступ считаются от кадра: на 360p и 1080p текст выглядит одинаково."""
    font = max(14, round(height * SUBTITLE_FONT_SHARE))
    margin = max(12, round(height * SUBTITLE_MARGIN_SHARE))
    return (
        f"FontName=DejaVu Sans,FontSize={font},Bold=1,PrimaryColour=&H00FFFFFF,"
        f"OutlineColour=&HC0000000,BorderStyle=1,Outline=2,Shadow=0,MarginV={margin}"
    )


def video_height(path: Path) -> int:
    completed = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=height",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
    )
    try:
        return int(completed.stdout.strip())
    except (TypeError, ValueError):
        return 360


class AssembleError(RuntimeError):
    """Собрать фильм нельзя: нет ffmpeg или клипов."""


@dataclass
class ShotClip:
    shot_id: str
    engine: str
    duration_s: float
    path: Path | None
    measured_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.path is not None and self.path.exists()


@dataclass
class AssembleReport:
    output: str
    expected_seconds: float
    actual_seconds: float = 0.0
    ok: list[ShotClip] = field(default_factory=list)
    missing: list[ShotClip] = field(default_factory=list)
    title: str | None = None
    music: str | None = None
    subtitles: str | None = None
    subtitle_mode: str | None = None
    assembled_at: str = ""

    @property
    def delta_seconds(self) -> float:
        return round(self.actual_seconds - self.expected_seconds, 2)

    @property
    def within_tolerance(self) -> bool:
        return abs(self.delta_seconds) <= TOLERANCE_S

    def as_dict(self) -> dict:
        return {
            "assembled_at": self.assembled_at,
            "output": self.output,
            "expected_seconds": round(self.expected_seconds, 2),
            "actual_seconds": round(self.actual_seconds, 2),
            "delta_seconds": self.delta_seconds,
            "material_seconds": self.material_seconds,
            "within_tolerance": self.within_tolerance,
            "tolerance_seconds": TOLERANCE_S,
            "shots_ok": len(self.ok),
            "shots_missing": len(self.missing),
            "ok": [clip.shot_id for clip in self.ok],
            "missing": [clip.shot_id for clip in self.missing],
            "by_engine": self._by_engine(),
            "title": self.title,
            "music": self.music,
            "subtitles": self.subtitles,
            "subtitle_mode": self.subtitle_mode,
        }

    @property
    def material_seconds(self) -> float:
        return round(sum(clip.measured_s or clip.duration_s for clip in self.ok), 2)

    def _by_engine(self) -> dict[str, dict[str, float]]:
        totals: dict[str, dict[str, float]] = {}
        for clip in self.ok:
            bucket = totals.setdefault(clip.engine, {"shots": 0, "seconds": 0.0})
            bucket["shots"] += 1
            bucket["seconds"] = round(bucket["seconds"] + clip.duration_s, 1)
        return totals


def ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        raise AssembleError("ffmpeg не найден в PATH")
    return binary


def ffprobe_duration(path: Path) -> float:
    completed = subprocess.run(  # noqa: S603 - свои аргументы
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return round(float(completed.stdout.strip()), 2)
    except ValueError:
        return 0.0


def measure(path: Path) -> float:
    """Фактическая длительность файла: план считается по материалу, не по бумаге."""
    return ffprobe_duration(path)


def collect_clips(board: Storyboard, clips_dir: Path) -> tuple[list[ShotClip], list[ShotClip]]:
    ok: list[ShotClip] = []
    missing: list[ShotClip] = []
    for shot in board.project.shots:
        candidate = clips_dir / f"{shot.id}.mp4"
        if shot.output and shot.output.path:
            from_output = Path(shot.output.path)
            if from_output.exists():
                candidate = from_output
            elif (clips_dir.parent / from_output).exists():
                candidate = clips_dir.parent / from_output
        exists = candidate.exists()
        clip = ShotClip(
            shot_id=shot.id,
            engine=shot.engine,
            duration_s=shot.duration_s,
            path=candidate if exists else None,
            measured_s=measure(candidate) if exists else 0.0,
        )
        (ok if clip.ok else missing).append(clip)
    return ok, missing


def _write_concat_list(clips: list[ShotClip], path: Path) -> None:
    lines = [f"file '{clip.path.resolve()}'" for clip in clips if clip.path]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603


def assemble(
    clips: list[ShotClip],
    output: Path,
    title: str | None = None,
    music: Path | None = None,
    workdir: Path | None = None,
) -> Path:
    """Склейка клипов; титры и музыка — необязательные наложения поверх."""
    if not clips:
        raise AssembleError("нет клипов для склейки")

    output.parent.mkdir(parents=True, exist_ok=True)
    workdir = workdir or output.parent
    concat_list = workdir / "concat.txt"
    _write_concat_list(clips, concat_list)

    base = [ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0"]
    material = round(sum(clip.measured_s or clip.duration_s for clip in clips), 2)

    if not title and not music:
        command = [*base, "-i", str(concat_list), "-c", "copy", str(output)]
        completed = _run(command)
        if completed.returncode != 0:
            raise AssembleError(completed.stderr.strip()[:400] or "ffmpeg упал на склейке")

        if abs(ffprobe_duration(output) - material) <= TOLERANCE_S:
            return output

        # Копия потока накопила расхождение — перекодируем по таймстемпам.
        remux = [
            *base,
            "-i",
            str(concat_list),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-vsync",
            "cfr",
            "-r",
            "24",
            str(output),
        ]
        completed = _run(remux)
        if completed.returncode != 0:
            raise AssembleError(completed.stderr.strip()[:400] or "ffmpeg упал на перекодировании")
        return output

    command = [*base, "-i", str(concat_list)]
    filters: list[str] = []
    mapping: list[str] = ["-map", "0:v:0"]

    if title:
        safe_title = title.replace(":", " ").replace("'", " ")
        filters.append(
            f"drawtext=fontfile={FONT}:text='{safe_title}':fontcolor=white:fontsize=42:"
            "x=(w-text_w)/2:y=h-90:box=1:boxcolor=black@0.45:boxborderw=14:enable='lt(t,4)'"
        )

    if music:
        if not music.exists():
            raise AssembleError(f"нет файла музыки: {music}")
        command += ["-i", str(music)]
        filters.append("[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=0[aout]")
        mapping += ["-map", "[aout]"]
    else:
        mapping += ["-map", "0:a:0?"]

    command += ["-filter_complex", ";".join(filters), *mapping]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", str(output)]
    completed = _run(command)
    if completed.returncode != 0:
        raise AssembleError(completed.stderr.strip()[:400] or "ffmpeg упал на наложении")
    return output


def attach_subtitles(
    film: Path,
    srt: Path,
    mode: str = "soft",
    workdir: Path | None = None,
) -> Path:
    """soft — отдельная дорожка mov_text, burn — вжигание через libass."""
    if mode not in {"soft", "burn"}:
        raise AssembleError(f"режим субтитров {mode!r} не поддерживается: soft или burn")
    if not srt.exists():
        raise AssembleError(f"нет файла субтитров: {srt}")

    workdir = workdir or film.parent
    target = workdir / f"{film.stem}.subs{film.suffix}"

    if mode == "soft":
        command = [
            ffmpeg(),
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(film),
            "-i",
            str(srt),
            "-map",
            "0",
            "-map",
            "1",
            "-c",
            "copy",
            "-c:s",
            "mov_text",
            "-metadata:s:s:0",
            "language=rus",
            str(target),
        ]
    else:
        style = subtitle_style(video_height(film))
        escaped = str(srt).replace(":", "\\:").replace("'", "\\'")
        command = [
            ffmpeg(),
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(film),
            "-vf",
            f"subtitles={escaped}:force_style='{style}'",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-c:a",
            "copy",
            str(target),
        ]

    completed = _run(command)
    if completed.returncode != 0:
        raise AssembleError(completed.stderr.strip()[:400] or "ffmpeg упал на субтитрах")
    target.replace(film)
    return film


def write_report(report: AssembleReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def assemble_board(
    board: Storyboard,
    clips_dir: Path,
    output: Path,
    report_path: Path,
    title: str | None = None,
    music: Path | None = None,
    subtitles: Path | None = None,
    subtitle_mode: str = "soft",
    allow_missing: bool = False,
) -> AssembleReport:
    ok, missing = collect_clips(board, clips_dir)
    if missing and not allow_missing:
        names = ", ".join(clip.shot_id for clip in missing[:5])
        more = "" if len(missing) <= 5 else f" и ещё {len(missing) - 5}"
        raise AssembleError(
            f"нет клипов для {len(missing)} шотов ({names}{more}). "
            "Сначала btf render или добавь --allow-missing"
        )

    expected = round(sum(clip.duration_s for clip in ok), 2)
    if not ok:
        raise AssembleError("ни одного готового клипа — собирать нечего")

    assemble(ok, output, title=title, music=music, workdir=output.parent)

    if subtitles is not None:
        attach_subtitles(output, subtitles, mode=subtitle_mode, workdir=output.parent)

    report = AssembleReport(
        output=str(output),
        expected_seconds=expected,
        actual_seconds=ffprobe_duration(output),
        ok=ok,
        missing=missing,
        title=title,
        music=str(music) if music else None,
        subtitles=str(subtitles) if subtitles else None,
        subtitle_mode=subtitle_mode if subtitles else None,
        assembled_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    write_report(report, report_path)
    return report
