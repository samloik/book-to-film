"""Процедура «глава → сцены → шоты»: бриф для модели и черновик без модели.

Бриф (`build_brief`) — это готовый промт: правила, ограничения схемы, текст
главы и требование вернуть YAML. Черновик (`draft_storyboard`) делит главу
на сцены и шоты механически, без обращения к LLM: он всегда валиден по схеме,
но промты в нём сырые.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from btf.importers.base import Chapter
from btf.models import MAX_VEO_DURATION_S

WORDS_PER_SHOT = 25  # один шот ≈ 4–8 с экрана, это 20–30 слов текста
MAX_PARAGRAPHS_PER_SCENE = 5
MAX_SHOTS_PER_SCENE = 4
VEO_PRICE_PER_SECOND = 0.40

SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+")
DIALOGUE_RE = re.compile(r"[«\"“]([^»\"”]{3,300})[»\"”]")
NUMBER_RE = re.compile(r"\b\d{1,4}(?:[.,]\d+)?\s?(?:%|год|года|лет|тыс|млн)?\b")
SFX_WORDS = ("дверь", "шаг", "ветер", "дождь", "гром", "скрип", "стук", "выстрел")
MUSIC_WORDS = ("титр", "финал", "финальные", "заголовок", "название главы", "конец")
REMOTION_WORDS = ("схема", "график", "таблица", "диаграмма", "карта", "план этажа", "титр")
BLENDER_WORDS = ("3d", "макет", "объёмн", "объемн", "модель", "разрез", "голограмма")

RULES = """\
Правила раскадровки:
1. Сцена меняется при смене места, времени, точки зрения или режима повествования.
2. Шот — одно действие или один план. Длительность Veo — не больше 8 секунд.
3. Движок: veo — люди и живая картинка; remotion — титры, цифры, схемы;
   blender — 3D-объекты и макросцены.
4. Промт: план (wide shot / medium close-up / macro), действие, свет, оптика.
5. negative_prompt обязателен для veo: "text, watermark" плюс типичные артефакты.
6. dialogue — только когда в тексте есть реплика: заполняются text и voice.
7. Не больше трёх референсов на шот; персонаж описывается одними и теми же словами.
"""

OUTPUT_FORMAT = """\
Ответ — только YAML-документ, без пояснений и без markdown-заборов:
schema_version: "1.0"
project:
  id: <slug проекта>
  title: <название>
  book: {title: <книга>, language: ru}
  chapters:
    - id: <slug главы>
      number: <номер>
      title: <название главы>
      scenes:
        - id: <sc_XX_YY>
          order: <1..n>
          title: <название сцены>
          shots:
            - id: <sh_XX_YY_ZZ>
              order: <1..n>
              beat: <одна фраза о происходящем>
              engine: veo | remotion | blender
              duration_s: <число, <= 8 для veo>
              prompt: <промт>
              negative_prompt: <для veo>
              status: planned
"""


@dataclass
class ShotDraft:
    beat: str
    engine: str
    duration_s: float
    prompt: str
    negative_prompt: str | None
    dialogue: str | None
    sfx: bool

    @property
    def cost_usd(self) -> float:
        return round(self.duration_s * VEO_PRICE_PER_SECOND, 2) if self.engine == "veo" else 0.0


def split_sentences(text: str) -> list[str]:
    parts = [part.strip() for part in SENTENCE_RE.split(text) if part.strip()]
    return parts or [text.strip()] if text.strip() else []


def chunk(items: list[str], size: int) -> list[list[str]]:
    if not items:
        return []
    return [items[index : index + size] for index in range(0, len(items), size)]


def pick_engine(text: str) -> str:
    lowered = text.lower()
    if any(word in lowered for word in BLENDER_WORDS):
        return "blender"
    if any(word in lowered for word in REMOTION_WORDS):
        return "remotion"
    if any(word in lowered for word in MUSIC_WORDS) and len(text.split()) < 25:
        return "remotion"
    return "veo"


def shot_prompt(beat: str, engine: str) -> tuple[str, str | None]:
    core = beat.rstrip(".")
    if engine == "veo":
        return (
            f"cinematic medium shot, {core}, natural light, shallow depth of field, "
            "slow camera move",
            "text, watermark, extra fingers, distorted hands, distorted face",
        )
    if engine == "remotion":
        return (f"motion graphics over dark plate: {core}, thin type, slow fade", None)
    return (f"3D scene: {core}, physically based materials, slow camera orbit", None)


def draft_shots(scene_text: str) -> list[ShotDraft]:
    """Механическая нарезка сцены: ~45 слов на шот, не больше 8 секунд у Veo."""
    sentences = split_sentences(scene_text)
    words_total = len(scene_text.split())
    count = max(1, min(MAX_SHOTS_PER_SCENE, -(-words_total // WORDS_PER_SHOT) or 1))
    groups = chunk(sentences, max(1, -(-len(sentences) // count))) if sentences else []

    shots: list[ShotDraft] = []
    for group in groups or [[scene_text]]:
        beat = " ".join(group).strip() or scene_text.strip()
        beat = beat[:200]
        engine = pick_engine(beat)
        dialogue_match = DIALOGUE_RE.search(beat)
        dialogue = dialogue_match.group(1).strip() if dialogue_match and engine == "veo" else None
        sfx = any(word in beat.lower() for word in SFX_WORDS)
        prompt, negative = shot_prompt(beat, engine)

        if engine == "remotion":
            duration = 6.0
        elif engine == "blender":
            duration = 6.0
        else:
            duration = float(min(MAX_VEO_DURATION_S, max(4, round(len(beat.split()) / 4) or 4)))

        shots.append(
            ShotDraft(
                beat=beat,
                engine=engine,
                duration_s=duration,
                prompt=prompt,
                negative_prompt=negative,
                dialogue=dialogue,
                sfx=sfx,
            )
        )
    return shots


def draft_storyboard(
    chapter: Chapter,
    project_id: str = "chernovik",
    project_title: str = "Черновик раскадровки",
    book_title: str = "Без названия",
) -> dict:
    """Глава → словарь, совместимый со схемой (schema_version 1.0)."""
    paragraphs = [part.strip() for part in chapter.text.split("\n\n") if part.strip()]
    groups = chunk(paragraphs, MAX_PARAGRAPHS_PER_SCENE) or [[chapter.text.strip()]]

    scenes = []
    for scene_index, group in enumerate(groups, start=1):
        scene_text = "\n\n".join(group)
        shots = draft_shots(scene_text)
        scenes.append(
            {
                "id": f"sc_{chapter.number:02d}_{scene_index:02d}",
                "order": scene_index,
                "title": f"Сцена {scene_index}",
                "synopsis": scene_text[:180],
                "shots": [
                    {
                        "id": f"sh_{chapter.number:02d}_{scene_index:02d}_{shot_index:02d}",
                        "order": shot_index,
                        "beat": shot.beat,
                        "engine": shot.engine,
                        "duration_s": shot.duration_s,
                        "prompt": shot.prompt,
                        **(
                            {"negative_prompt": shot.negative_prompt}
                            if shot.negative_prompt
                            else {}
                        ),
                        "status": "planned",
                        "audio": (
                            {"mode": "dialogue", "text": shot.dialogue, "voice": "ru-female-warm"}
                            if shot.dialogue
                            else {"mode": "sfx"} if shot.sfx else {"mode": "none"}
                        ),
                        **({"cost": {"estimated_usd": shot.cost_usd}} if shot.cost_usd else {}),
                    }
                    for shot_index, shot in enumerate(shots, start=1)
                ],
            }
        )

    return {
        "schema_version": "1.0",
        "project": {
            "id": project_id,
            "title": project_title,
            "book": {"title": book_title, "language": "ru"},
            "chapters": [
                {
                    "id": chapter.id,
                    "number": chapter.number,
                    "title": chapter.title,
                    "source_file": f"chapters/{chapter.id}.md",
                    "scenes": scenes,
                }
            ],
        },
    }


def build_brief(
    chapter: Chapter,
    project_id: str = "film",
    book_title: str = "Без названия",
) -> str:
    """Готовый промт для модели: правила + текст главы + формат ответа."""
    return f"""\
Ты — режиссёр раскадровки. Разбей главу книги на сцены и шоты для
Veo 3.1 (живая картинка), Remotion (титры и инфографика) и Blender (3D).

{RULES}
Ограничения схемы:
- engine только veo | remotion | blender; duration_s > 0 и <= 60, у veo <= 8;
- refs не больше 3; audio.mode только none | dialogue | sfx | music | mixed;
- лишние поля запрещены, каждая сцена и каждый шот имеют уникальный id;
- status на этом этапе — planned.

{OUTPUT_FORMAT}
Глава для разбора:
id: {chapter.id}
номер: {chapter.number}
название: {chapter.title}
текст:
\"\"\"
{chapter.text}
\"\"\"
"""
