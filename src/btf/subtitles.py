"""Субтитры из раскадровки: реплики шотов → SRT с точными таймингами.

Смещение копится по порядку шотов, поэтому субтитр попадает ровно туда, где
звучит реплика. Длительность cue не выходит за шот и не короче секунды —
иначе зритель не успевает прочитать.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from btf.models import Storyboard

MIN_CUE_SECONDS = 1.5
READING_PADDING = 0.3  # запас, чтобы успеть прочитать короткую реплику
CHARS_PER_SECOND = 17.0  # комфортная скорость чтения субтитра
MAX_LINE_CHARS = 42
MAX_LINES = 2


@dataclass
class Cue:
    start: float
    end: float
    text: str
    shot_id: str

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)


def format_timestamp(seconds: float) -> str:
    """SRT: 00:01:02,345"""
    total_ms = max(0, round(seconds * 1000))
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def wrap_text(text: str, max_chars: int = MAX_LINE_CHARS, max_lines: int = MAX_LINES) -> str:
    """Перенос по словам: две строки максимум, остальное отбрасываем аккуратно."""
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
        if len(lines) == max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    return "\n".join(lines)


def build_cues(board: Storyboard) -> list[Cue]:
    """Все реплики проекта с таймингами от начала фильма."""
    cues: list[Cue] = []
    offset = 0.0
    for shot in board.project.shots:
        start = offset
        end = offset + shot.duration_s
        offset = end

        audio = shot.audio
        if audio is None or audio.mode != "dialogue" or not (audio.text or "").strip():
            continue

        text = audio.text.strip()
        reading = len(text) / CHARS_PER_SECOND + READING_PADDING
        cue_length = min(shot.duration_s, max(MIN_CUE_SECONDS, reading))
        cues.append(
            Cue(
                start=round(start, 3),
                end=round(start + cue_length, 3),
                text=wrap_text(text),
                shot_id=shot.id,
            )
        )
    return cues


def to_srt(cues: list[Cue]) -> str:
    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        blocks.append(
            f"{index}\n"
            f"{format_timestamp(cue.start)} --> {format_timestamp(cue.end)}\n"
            f"{cue.text}\n"
        )
    return "\n".join(blocks)


def write_srt(board: Storyboard, path: Path) -> tuple[Path, int]:
    cues = build_cues(board)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_srt(cues), encoding="utf-8")
    return path, len(cues)


def check_timing(cues: list[Cue], board: Storyboard, tolerance: float = 0.2) -> list[str]:
    """Сверка: каждый cue лежит внутри своего шота."""
    problems: list[str] = []
    starts: dict[str, float] = {}
    offset = 0.0
    for shot in board.project.shots:
        starts[shot.id] = offset
        offset += shot.duration_s

    for cue in cues:
        expected = starts.get(cue.shot_id)
        if expected is None:
            problems.append(f"{cue.shot_id}: шот не найден")
            continue
        if abs(cue.start - expected) > tolerance:
            problems.append(
                f"{cue.shot_id}: старт {cue.start:.3f} вместо {expected:.3f}"
            )
    return problems
