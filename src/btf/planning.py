"""Процедура «глава → сцены → шоты»: бриф для модели и черновик без модели.

Бриф (`build_brief`) — это готовый промт: правила, ограничения схемы, текст
главы и требование вернуть YAML. Черновик (`draft_storyboard`) делит главу
на сцены и шоты механически, без обращения к LLM: он всегда валиден по схеме,
но промты в нём сырые.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from btf.importers.base import Chapter
from btf.models import MAX_VEO_DURATION_S, Storyboard
from btf.pricing import Prices, PricesError, load_prices

WORDS_PER_SHOT = 25  # один шот ≈ 4–8 с экрана, это 20–30 слов текста
MAX_PARAGRAPHS_PER_SCENE = 5
MAX_SHOTS_PER_SCENE = 4

# Потолок раскадровки: он же попадает в бриф, чтобы модель не дробила сцену зря.
LIMIT_WORDS_PER_SHOT = 40
LIMIT_SHOTS_PER_CHAPTER = 24
LIMIT_SECONDS_PER_SHOT = 7.0

SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+")
DIALOGUE_RE = re.compile(r"[«\"“]([^»\"”]{3,300})[»\"”]")
NUMBER_RE = re.compile(r"\b\d{1,4}(?:[.,]\d+)?\s?(?:%|год|года|лет|тыс|млн)?\b")
SFX_WORDS = ("дверь", "шаг", "ветер", "дождь", "гром", "скрип", "стук", "выстрел")
MUSIC_WORDS = ("титр", "финал", "финальные", "заголовок", "название главы", "конец")
REMOTION_WORDS = ("схема", "график", "таблица", "диаграмма", "карта", "план этажа", "титр")
BLENDER_WORDS = ("3d", "макет", "объёмн", "объемн", "модель", "разрез", "голограмма")

OVERSPEND_FACTOR = 1.5  # во сколько раз факт может превысить прогноз без --force
OVERSPEND_MIN_SECONDS = 30.0  # на коротких текстах прогноз шумит — проверку не включаем


def expected_seconds(chapter: Chapter, seconds_per_1000: float | None = None) -> float:
    """Сколько секунд экрана ожидается от главы такого объёма."""
    if seconds_per_1000 is None:
        from btf.forecast import SECONDS_PER_1000_WORDS

        seconds_per_1000 = SECONDS_PER_1000_WORDS
    words = len(chapter.text.split())
    return round(words / 1000 * seconds_per_1000, 1)


def overspend(data: dict, chapter: Chapter) -> dict[str, float]:
    """Сравнение готовой раскадровки с прогнозом по объёму текста."""
    board = Storyboard.model_validate(data)
    actual = round(sum(shot.duration_s for shot in board.project.shots), 1)
    predicted = expected_seconds(chapter)
    ratio = round(actual / predicted, 2) if predicted else 0.0
    return {
        "actual_seconds": actual,
        "predicted_seconds": predicted,
        "ratio": ratio,
        "limit_seconds": round(predicted * OVERSPEND_FACTOR, 1),
        "shots": len(board.project.shots),
        "exceeds": ratio > OVERSPEND_FACTOR and predicted >= OVERSPEND_MIN_SECONDS,
    }


def shot_limits(chapter: Chapter) -> dict[str, float]:
    """Сколько шотов и секунд разрешено главе.

    Лимит согласован с предохранителем: секунды не могут превышать прогноз
    больше чем в OVERSPEND_FACTOR раз, иначе бриф сам провоцирует перебор.
    """
    words = len(chapter.text.split())
    predicted = expected_seconds(chapter)
    seconds_budget = round(predicted * OVERSPEND_FACTOR, 1)

    by_words = -(-words // LIMIT_WORDS_PER_SHOT)  # ceil
    by_seconds = int(seconds_budget // LIMIT_SECONDS_PER_SHOT)
    shots = max(4, min(LIMIT_SHOTS_PER_CHAPTER, by_words, by_seconds))
    return {
        "words": words,
        "shots": int(shots),
        "scenes": max(1, -(-int(shots) // MAX_SHOTS_PER_SCENE)),
        "seconds": round(int(shots) * LIMIT_SECONDS_PER_SHOT, 1),
        "per_scene": MAX_SHOTS_PER_SCENE,
        "predicted_seconds": predicted,
        "seconds_budget": seconds_budget,
    }


RULES = """\
Правила раскадровки:
1. Сцена меняется при смене места, времени, точки зрения или режима повествования.
2. Шот — одно действие или один план. Длительность Veo — не больше 8 секунд.
3. Движок: veo — люди и живая картинка; remotion — титры, цифры, схемы;
   blender — 3D-объекты и макросцены.
4. Промт: план (wide shot / medium close-up / macro), действие, свет, оптика.
5. negative_prompt обязателен для veo: "text, watermark" плюс типичные артефакты.
6. Дробить текст мельче лимита запрещено: лучше меньше шотов, но каждый по делу.
6. dialogue — только когда в тексте есть реплика: заполняются text и voice.
8. Не больше трёх референсов на шот; персонаж описывается одними и теми же словами.
"""

OUTPUT_FORMAT = """\
Пример формы ответа (значения — реальные, не заглушки):

schema_version: "1.0"
project:
  id: steklyannyy_sad
  title: Стеклянный сад
  book: {title: Стеклянный сад, language: ru}
  chapters:
    - id: glava_01
      number: 1
      title: Дом у обрыва
      scenes:
        - id: sc_01_01
          order: 1
          title: Дом на обрыве, рассвет
          shots:
            - id: sh_01_01_01
              order: 1
              beat: общий план дома в тумане
              engine: veo
              duration_s: 8
              prompt: wide shot of a cliff house in fog, slow push in, cold light
              negative_prompt: text, watermark, distorted hands
              status: planned
              audio: {mode: none}

Верни ровно такую структуру, но со своими значениями: настоящие id, числа,
названия и промты. Шаблонные значения (<...>) и пояснения вокруг YAML запрещены.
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

    def cost_usd(self, veo_price: float | None) -> float:
        """Цена шота: только Veo стоит денег, ставка приходит из prices.yaml."""
        if self.engine != "veo" or not veo_price:
            return 0.0
        return round(self.duration_s * veo_price, 2)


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
    prices: Prices | None = None,
) -> dict:
    """Глава → словарь, совместимый со схемой (schema_version 1.0)."""
    if prices is None:
        try:
            prices = load_prices()
        except PricesError:
            prices = None
    veo_price = prices.veo.with_audio_per_second if prices else None

    paragraphs = [part.strip() for part in chapter.text.split("\n\n") if part.strip()] or [
        chapter.text.strip()
    ]
    limits = shot_limits(chapter)
    max_scenes = max(1, int(limits["scenes"]))
    per_scene = max(1, -(-len(paragraphs) // max_scenes))
    groups = chunk(paragraphs, per_scene) or [[chapter.text.strip()]]

    scenes = []
    for scene_index, group in enumerate(groups, start=1):
        scene_text = "\n\n".join(group)
        shots = draft_shots(scene_text)[: int(limits["per_scene"])]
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
                        **(
                            {"cost": {"estimated_usd": shot.cost_usd(veo_price)}}
                            if shot.cost_usd(veo_price)
                            else {}
                        ),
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
    """Готовый промт для модели: правила + лимиты главы + текст + формат ответа."""
    limits = shot_limits(chapter)
    return f"""\
Ты — режиссёр раскадровки. Разбей главу книги на сцены и шоты для
Veo 3.1 (живая картинка), Remotion (титры и инфографика) и Blender (3D).

Потолок для этой главы ({limits['words']} слов) — превышать нельзя:
- шотов не больше {limits['shots']} (1 шот на 40 слов, максимум {LIMIT_SHOTS_PER_CHAPTER});
- сцен не больше {limits['scenes']} (не больше {limits['per_scene']} шотов в сцене);
- суммарно не больше {limits['seconds']:g} секунд видео (средний шот {LIMIT_SECONDS_PER_SHOT:g} с).
Если текст не помещается — сокращай число шотов, а не длину: Veo всё равно
принимает не больше 8 секунд на клип.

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


def read_chapter_file(path: Path) -> Chapter:
    """chapters/<id>.md → Chapter: первый заголовок '# …' — название главы."""
    raw = path.read_text(encoding="utf-8")
    first, _, rest = raw.partition("\n")
    if first.startswith("# "):
        title = first[2:].strip()
        body = rest.strip()
    else:
        title = path.stem
        body = raw.strip()
    return Chapter(
        id=path.stem,
        number=chapter_number(path.parent, path.stem),
        title=title,
        text=body,
    )


def chapter_number(chapters_dir: Path, chapter_id: str) -> int:
    """Номер главы из book.json; если его нет — 1."""
    manifest = chapters_dir / "book.json"
    if not manifest.exists():
        return 1
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return 1
    for item in payload.get("chapters", []):
        if item.get("id") == chapter_id:
            return int(item.get("number", 1))
    return 1


def summarize(data: dict) -> dict:
    """Сводка по раскадровке: шоты, секунды, разбивка по движкам, деньги за Veo."""
    board = Storyboard.model_validate(data)
    shots = board.project.shots
    veo_seconds = board.project.duration_by_engine().get("veo", 0.0)
    try:
        veo_price = load_prices().veo.with_audio_per_second
    except PricesError:
        veo_price = 0.0
    return {
        "chapters": len(board.project.chapters),
        "scenes": sum(len(chapter.scenes) for chapter in board.project.chapters),
        "shots": len(shots),
        "seconds": round(sum(shot.duration_s for shot in shots), 1),
        "by_engine": board.project.duration_by_engine(),
        "veo_seconds": round(veo_seconds, 1),
        "veo_cost_usd": round(veo_seconds * veo_price, 2),
    }


def write_scene_file(data: dict, path: Path) -> None:
    """Запись раскадровки в YAML с сохранением порядка ключей."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
