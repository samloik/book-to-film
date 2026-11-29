# Book to Film

Пайплайн экранизации книги: текст → раскадровка → клипы → финальный фильм.
Оркестратор — [Hermes Agent](https://github.com/NousResearch/hermes-agent), рендер-движки —
Veo, Remotion и Blender, сборка — FFmpeg.

## Схема пайплайна

```
книга (EPUB/FB2/PDF/DOCX)
      │  btf import
      ▼
chapters/*.md + book.json          главы, метаданные, сверка по числу слов
      │  btf plan
      ▼
scenes/<chapter>.yaml              раскадровка: Project → Chapter → Scene → Shot
      │  btf validate
      ▼
валидная раскадровка               одна схема для всех движков
      │  btf cost
      ▼
build/cost-report.md               прогноз денег до первого платного вызова
      │  btf render
      ▼
clips/<shot_id>.mp4                veo | remotion | blender, DRY_RUN по умолчанию
      │  btf assemble
      ▼
build/film.mp4 + report.json       склейка, звук, титры
```

## Структура

| Путь | Назначение |
|---|---|
| `src/btf/` | пакет пайплайна (CLI `btf`) |
| `schema/` | JSON Schema раскадровки — контракт между этапами |
| `chapters/` | главы после импорта (в git не попадают: текст книги) |
| `scenes/` | раскадровки по главам, YAML, версионируются |
| `clips/` | рендеры шотов (в git не попадают) |
| `build/` | финальная сборка и отчёты (в git не попадают) |
| `examples/reference/` | эталонная раскадровка руками, образец качества |
| `tests/` | тесты |
| `docs/` | проектные заметки |

## Быстрый старт

```bash
make setup     # venv и зависимости разработки (Python 3.10+, проверено на 3.14)
make check     # ruff + pytest
```

Интерпретатор можно переопределить: `make setup PYTHON=python3.12`.

Единственный обязательный ключ — `GOOGLE_API_KEY` для Veo; без него всё работает
в `DRY_RUN=1` на заглушках FFmpeg. Переменные окружения — в `.env` (шаблон: `.env.example`).

## Конфигурация

Настройки (пути, лимиты, движки) — в `config.yaml`, секреты — только в `.env`:

```
config.yaml   пути каталогов, max_shot_duration_s, движки, max_budget_usd
.env          GOOGLE_API_KEY, DRY_RUN (в git не попадает)
BTF_CONFIG    переменная окружения: путь к другому config.yaml
```

Приоритет: аргументы → окружение → `.env` → `config.yaml` → дефолты модели.
Защита от случайных трат: `effective_dry_run` остаётся True, пока нет ключа,
даже при `DRY_RUN=0`; перед платным вызовом код обязан звать `settings.require_live_mode()`.

## Импорт книги

```bash
btf import книга.epub                 # → chapters/*.md + chapters/book.json
btf import книга.fb2 --out other/     # другой каталог
```

- EPUB: разбор через ebooklib, порядок — spine, названия глав — из оглавления (TOC), служебные `nav.xhtml`/`cover.xhtml` пропускаются; текст собирается по абзацам, разметка вычищается
- FB2: разбор через lxml, границы глав — верхний уровень `<section>`, метаданные из `title-info`
- PDF: границы глав — закладки (`get_toc`), если их нет — по крупному шрифту (на 25 % больше основного); скан без текстового слоя отвергается с подсказкой про OCR, а не даёт пустые главы
- DOCX: главы по стилям `Heading*`/`Заголовок*`, плюс распознавание «Глава 1» / «Часть II» без стилей; метаданные из `core_properties`
- `id` главы — транслит названия (`Дом у обрыва` → `dom_u_obryva`), дубли получают `_2`, `_3`
- `book.json`: название, автор, язык, формат, список глав с числом слов и `total_words`

## Нормализация текста

Включается автоматически при импорте (`--no-normalize` отключает):

- склейка переносов: `об-\nрыва` → `обрыва`
- убираются мягкие переносы, BOM, неразрывные и нулевые пробелы
- выкидываются строки-номера страниц (`12`, `— 12 —`) и повторяющиеся колонтитулы (детект по совпадению коротких строк в ≥60 % глав; на 1–2 главах не срабатывает намеренно)
- одиночный перевод строки склеивается в пробел, двойной становится границей абзаца
- дубль заголовка в первой строке текста удаляется
- проверка кодировки: доля кириллицы < 50 % или символ `�` → предупреждение о битом тексте
- сверка слов: `total_words_raw` → `total_words` и `word_delta_pct` в `book.json`; потеря больше 1 % на главе от 200 слов — предупреждение

Проверка на демо-книге:

```
kniga.epub: «Стеклянный сад» — глав 2, слов 39, файлы в chapters/
  dom_u_obryva.md  Дом у обрыва  (19 слов)
  steklyannyy_sad.md  Стеклянный сад  (20 слов)
```

## Планирование: глава → сцены → шоты

Правила и чек-лист — `docs/planning.md`. В коде два пути (`src/btf/planning.py`):

- `build_brief(chapter)` — готовый промт для модели: правила, ограничения схемы, текст главы, требования к формату ответа. Ответ модели проверяется `btf validate`
- `draft_storyboard(chapter)` — черновик без модели: сцена = до 5 абзацев, шот ≈ 25 слов (4–8 с), движок по содержимому (`схема/титр` → Remotion, `макет/3D` → Blender, иначе Veo), реплики в кавычках → `audio.mode: dialogue`

Черновик всегда валиден по схеме и сразу показывает структуру и стоимость; промты в нём сырые — их доводит модель или человек.

## Раскадровка из главы: `btf plan`

```bash
btf plan дом_у_обрыва --brief        # только бриф → briefs/<id>.md
btf plan дом_у_обрыва                # черновик без модели → scenes/<id>.yaml
btf plan дом_у_обрыва --via          # бриф → hermes -z → проверка → запись (+1 ретрай)
btf plan дом_у_обрыва --from answer.yaml   # готовый ответ модели
```

- `--brief` печатает промт: правила, ограничения схемы, текст главы, пример формы ответа
- `--via` зовёт `hermes -z` (одна попытка + один ретрай с текстом ошибок валидатора в промте); модель и провайдер берутся из конфига Hermes, отдельного ключа не нужно
- `--from` принимает YAML или JSON, снимает markdown-заборы и отрезает пояснения после документа
- любой режим заканчивается валидацией записанного файла; при ошибке файл не создаётся, код возврата 1
- в конце печатается сводка: сцены, шоты, секунды по движкам, стоимость Veo

Прогон на реальной главе (6 абзацев): 5 сцен, 13 шотов, 81 с, Veo 55 с = 22,00 $, время ответа модели ~1 мин 40 с.

## Стоимость

Деньги живут только в `prices.yaml` — в коде нет ни одной ставки:

```yaml
meta: {currency: USD, checked_at: "2026-11-28"}
veo: {with_audio_per_second: 0.40, without_audio_per_second: 0.20, four_k_with_audio_per_second: 0.60}
remotion: {local_per_second: 0.0}
blender: {local_per_second: 0.0}
llm: {per_chapter_usd: 0.02}
```

```bash
btf cost scenes/                      # таблица по движкам
btf cost scenes/ --retries 2          # пессимистичный запас на перегенерации
btf cost scenes/ --json               # для отчётов и скриптов
```

```
движок     шоты  секунды      сумма
veo            7     50.0     20.00 $
remotion       3     18.0      0.00 $
blender        2     11.0      0.00 $
модель         2        —      0.04 $
------------------------------------
итого                         20.04 $
запас      ×1.5               30.04 $
```

- ставка Veo берётся со звуком: клип всегда приходит с аудиодорожкой
- Remotion и Blender локально бесплатны — платит CPU
- если цена в каталоге помечена `null`, движок попадает в `unpriced` и в отчёте пишется «не оценён», а не ноль
- `BTF_PRICES` — путь к другому каталогу цен

## Прогноз на книгу

```bash
btf forecast chapters/ --report build/cost-report.md
```

Считает по объёму текста, без обращения к API: `72 с экрана на 1000 слов`, средний шот 7 с, три сценария — только Veo, гибрид 60×40, только графика. Пишет `build/cost-report.md` с таблицей по главам и сверкой прогноза с уже готовой раскадровкой первой главы.

```
Глав: 3, слов: 1872, 2.2 мин экрана
  только Veo                    19 шотов, Veo    135 с =    53.94 $
  гибрид 60×40                  19 шотов, Veo     81 с =    32.38 $
  только Remotion и Blender     19 шотов, Veo      0 с =     0.06 $
  сверка с dom_u_obryva: прогноз 45 с, факт 32 с (-28.7 %)
```

Допущения меняются флагами `--seconds-per-1000` и `--shot-seconds`.

## Лимит бюджета и факт против плана

```bash
btf budget check scenes/                       # отказ, если смета выше max_budget_usd
btf budget record --shot sh_01 --seconds 8     # записать фактическую трату
btf budget report scenes/ --out build/cost-actual.json
```

```
$ btf budget check examples/reference/steklyannyy_sad.yaml   # лимит 0
отказ: смета 20.04 $ превышает лимит 0.00 $ (запас 20.04 $). Рендер не запущен.

$ btf budget check examples/reference/steklyannyy_sad.yaml   # лимит 25
смета 20.04 $ из 25.00 $ (запас 20.04 $) — внимание: близко к лимиту
```

- лимит — `budget.max_budget_usd` в `config.yaml`, предупреждение начинается с `warn_at_percent` (80 %)
- журнал трат — `build/spend.json`, плюс `build/cost-actual.json` с планом, фактом и разницей по каждому движку
- предохранитель вызывается перед рендером: платный вызов невозможен, пока смета не пройдёт проверку

## Рендер заглушек

```bash
btf render scenes/ --clips clips/          # цветные плейсхолдеры вместо вызовов Veo
btf render scenes/ --limit 3               # только первые три шота
btf render scenes/ --no-write              # не менять статусы в раскадровке
```

- клип — сплошной цвет по движку (Veo синий, Remotion янтарный, Blender зелёный), в центре `id  движок  длительность`, аудиодорожка — тишина нужной длины
- после рендера статус шота становится `rendered`, заполняются `output.path` и `cost` (`actual_usd: 0`, деньги не тратились), в `notes` пишется «заглушка»
- `--live` пока отказывает: платный рендер не подключён
- 12 шотов эталона (79 с видео) рендерятся за ~38 с, 184 КБ на диске

## Сборка фильма

```bash
btf assemble scenes/ --clips clips/ --out build/film.mp4 --report build/report.json
btf assemble scenes/ --title "Стеклянный сад"      # титр на первых 4 секундах
btf assemble scenes/ --music track.m4a              # подложка, amix с репликами
btf assemble scenes/ --allow-missing                # собрать из готового, пропуски в отчёт
```

- клипы берутся из `output.path` шота, иначе из `clips/<shot_id>.mp4`; порядок — строго по раскадровке
- без флага `--allow-missing` сборка отказывается, пока хоть один клип отсутствует: недоделанный фильм не считается готовым
- в отчёт пишутся план и факт длительности, `delta_seconds`, списки `ok` и `missing`, разбивка по движкам
- на эталоне: 12 клипов, план 79,0 с, факт 79,13 с (разница +0,13 с), 154 КБ

## Схема раскадровки

`schema/scene.schema.json` (JSON Schema 2020-12) — единственный контракт между этапами:

```
project
└── chapters[]            id, number, title, source_file
    └── scenes[]          id, order, title, location, time_of_day, synopsis
        └── shots[]       id, order, beat, engine, duration_s, prompt,
                          negative_prompt, refs[], audio, status, cost, output
```

Жёсткие правила, зашитые в схему:

- `engine` — только `veo`, `remotion`, `blender`
- шот на Veo не длиннее **8 с** (`if engine == veo → duration_s <= 8`), остальные — до 60 с
- `status: rendered` требует `output` и `cost` — отрендеренный шот не может быть без файла и цены
- лишние поля запрещены: опечатка в имени поля валит проверку, а не теряется молча
- `refs` — не больше 3, `audio.mode` — `none | dialogue | sfx | music | mixed`

Примеры: `schema/examples/basic.json`, `three-engines.json`, `with-audio.json`;
негативный кейс — `invalid-veo-duration.json` (Veo на 12 с).

## Проверка раскадровки

```bash
btf validate scenes/glava_01.yaml     # файл
btf validate schema/examples/         # все *.json каталога
btf validate --quiet scenes/          # только ошибки
```

Ошибка называет файл, путь поля и нарушенное правило, код возврата 1:

```
schema/examples/invalid-veo-duration.json:
  project.chapters[0].scenes[0].shots[0].duration_s: 12 is greater than the maximum of 8
```

Модели на pydantic (`src/btf/models.py`) повторяют правила схемы и добавляют
удобные вычисления: `project.shots`, `project.duration_by_engine()`,
`scene.total_duration_s`.

## Эталонная раскадровка

`examples/reference/steklyannyy_sad.yaml` — ручной образец качества на 2 главы:

- 6 сцен, 12 шотов, 79 с экранного времени
- Veo 50 с (7 шотов), Remotion 18 с (титры и инфографика), Blender 11 с (3D)
- аудио: две реплики с текстом, музыка, sfx, mixed, none
- 50 секунд Veo по 0,40 $/с — оценка **20 $**, зашита в `cost.estimated_usd` и проверяется тестом

`btf validate examples/reference/steklyannyy_sad.yaml` → `OK — глав 2, шотов 12, 79.0 с`.

## Ограничения хоста

- GPU нет: Blender-сцены рендерятся на CPU, тяжёлые сцены — в облако
- системный Node 12: Remotion требует Node 18+, ставится через nvm (`.nvmrc`)
- Veo платный: 0,40 $ за секунду с аудио, поэтому сначала `btf cost`, потом `btf render`

## Node для Remotion

Системный `/usr/bin/node` — v12, его не трогаем: на нём висят системные пакеты.
Node 20 живёт в `~/.nvm` рядом:

```bash
nvm install 20          # один раз, версия уже стоит
nvm use                 # читает .nvmrc из корня проекта → Node 20
node -v                 # v20.x
npx remotion --version  # доступен после установки зависимостей фронтенда
```

`nvm use` без аргументов берёт версию из `.nvmrc` (сейчас `20`). Проверка, что
системный Node цел: `/usr/bin/node -v` → `v12.22.9`.

## План работ

Борда: plan-manager, план `book_to_film_karkas_proekta_i_skhema_stsen`
(истории: скелет и окружение → схема сцен → импорт → шот-лист → стоимость → заглушки и сборка).
