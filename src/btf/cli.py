"""CLI пайплайна. Пока одна команда: validate."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError as PydanticValidationError

from btf import __version__
from btf.answer import AnswerError, parse_answer
from btf.assemble import AssembleError, assemble_board
from btf.budget import (
    DEFAULT_ACTUAL_REPORT,
    DEFAULT_LEDGER,
    BudgetError,
    check_budget,
    compare_plan_and_actual,
    load_ledger,
    record_spend,
    write_actual_report,
)
from btf.config import load_settings
from btf.forecast import (
    SCENARIOS,
    SECONDS_PER_1000_WORDS,
    SHOT_SECONDS,
    ForecastError,
    compare_with_scene,
    forecast_book,
    load_book,
    render_report,
)
from btf.importers import ImportError_, import_book, write_book
from btf.models import Storyboard
from btf.planning import (
    OVERSPEND_FACTOR,
    build_brief,
    draft_storyboard,
    overspend,
    read_chapter_file,
    summarize,
    write_scene_file,
)
from btf.pricing import Estimate, LineItem, PricesError, estimate, format_estimate, load_prices
from btf.render import RenderError, apply_results, render_board
from btf.schema import (
    SchemaNotFound,
    describe,
    iter_candidates,
    make_validator,
    read_document,
    validate_document,
)
from btf.subtitles import build_cues, check_timing, to_srt


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="btf",
        description="Book to Film — раскадровка из книги и рендер",
    )
    parser.add_argument("--version", action="version", version=f"btf {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser(
        "validate",
        help="проверить раскадровку по схеме",
        description="Валидирует файл или все *.json каталога. Exit 1, если есть нарушения.",
    )
    validate.add_argument("path", nargs="+", type=Path, help="файл или каталог")
    validate.add_argument(
        "--quiet",
        action="store_true",
        help="печатать только ошибки",
    )

    importer = sub.add_parser(
        "import",
        help="разобрать книгу на главы",
        description="EPUB/FB2 → chapters/<id>.md + book.json",
    )
    importer.add_argument("path", type=Path, help="файл книги")
    importer.add_argument(
        "--out",
        type=Path,
        default=Path("chapters"),
        help="каталог для глав (по умолчанию chapters)",
    )
    importer.add_argument(
        "--no-normalize",
        dest="normalize",
        action="store_false",
        help="не чистить переносы, колонтитулы и номера страниц",
    )

    planner = sub.add_parser(
        "plan",
        help="раскадровка главы: бриф, ответ модели или черновик",
        description="Глава → scenes/<id>.yaml со сценами и шотами.",
    )
    planner.add_argument("chapter", help="id главы или путь к chapters/<id>.md")
    planner.add_argument(
        "--chapters",
        type=Path,
        default=Path("chapters"),
        help="каталог с главами (по умолчанию chapters)",
    )
    planner.add_argument(
        "--out",
        type=Path,
        default=Path("scenes"),
        help="куда писать раскадровку (по умолчанию scenes)",
    )
    planner.add_argument(
        "--briefs",
        type=Path,
        default=Path("briefs"),
        help="куда писать брифы (по умолчанию briefs)",
    )
    group = planner.add_mutually_exclusive_group()
    group.add_argument("--brief", action="store_true", help="только собрать бриф для модели")
    group.add_argument("--from", dest="answer", type=Path, help="взять готовый ответ модели")
    group.add_argument(
        "--via",
        action="store_true",
        help="позвать Hermes one-shot и проверить ответ",
    )
    planner.add_argument("--quiet", action="store_true", help="печатать только ошибки")
    planner.add_argument(
        "--force",
        action="store_true",
        help="записать раскадровку даже при переборе по секундам",
    )

    cost = sub.add_parser(
        "cost",
        help="оценка стоимости по раскадровке",
        description="Считает шоты, секунды и деньги по ценам из prices.yaml.",
    )
    cost.add_argument("path", nargs="+", type=Path, help="файл или каталог раскадровок")
    cost.add_argument(
        "--retries",
        type=float,
        default=1.5,
        help="коэффициент перегенераций для пессимистичной оценки (по умолчанию 1.5)",
    )
    cost.add_argument("--json", action="store_true", help="вывести смету в JSON")
    cost.add_argument("--no-llm", action="store_true", help="не учитывать проход моделью")

    forecaster = sub.add_parser(
        "forecast",
        help="прогноз стоимости книги до рендера",
        description="Слова книги → секунды экрана → деньги по трём сценариям.",
    )
    forecaster.add_argument(
        "book",
        type=Path,
        help="каталог глав с book.json или сам book.json",
    )
    forecaster.add_argument(
        "--report",
        type=Path,
        default=Path("build/cost-report.md"),
        help="куда писать отчёт (по умолчанию build/cost-report.md)",
    )
    forecaster.add_argument(
        "--scenes",
        type=Path,
        default=Path("scenes"),
        help="каталог раскадровок для сверки первой главы",
    )
    forecaster.add_argument(
        "--seconds-per-1000",
        type=float,
        default=SECONDS_PER_1000_WORDS,
        help="секунд экрана на 1000 слов текста",
    )
    forecaster.add_argument(
        "--shot-seconds",
        type=float,
        default=SHOT_SECONDS,
        help="средняя длина шота в секундах",
    )

    budget = sub.add_parser(
        "budget",
        help="лимит бюджета и факт против плана",
        description="Проверка сметы против max_budget_usd, журнал трат и отчёт.",
    )
    budget_sub = budget.add_subparsers(dest="budget_command", required=True)

    b_check = budget_sub.add_parser("check", help="проверить смету против лимита")
    b_check.add_argument("path", nargs="+", type=Path, help="раскадровки")

    b_record = budget_sub.add_parser("record", help="записать фактическую трату")
    b_record.add_argument("--shot", required=True, help="id шота")
    b_record.add_argument("--engine", default="veo", help="движок (по умолчанию veo)")
    b_record.add_argument("--seconds", type=float, required=True, help="секунды рендера")
    b_record.add_argument("--usd", type=float, default=None, help="сумма; иначе по prices.yaml")
    b_record.add_argument(
        "--ledger",
        type=Path,
        default=DEFAULT_LEDGER,
        help="файл журнала (по умолчанию build/spend.json)",
    )

    b_report = budget_sub.add_parser("report", help="отчёт факт против плана")
    b_report.add_argument("path", nargs="+", type=Path, help="раскадровки")
    b_report.add_argument(
        "--ledger",
        type=Path,
        default=DEFAULT_LEDGER,
        help="файл журнала (по умолчанию build/spend.json)",
    )
    b_report.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_ACTUAL_REPORT,
        help="куда писать отчёт (по умолчанию build/cost-actual.json)",
    )

    render = sub.add_parser(
        "render",
        help="рендер шотов (пока заглушки)",
        description="Плейсхолдеры FFmpeg: цвет по движку, подпись шота, тишина.",
    )
    render.add_argument("path", nargs="+", type=Path, help="раскадровки")
    render.add_argument(
        "--clips",
        type=Path,
        default=Path("clips"),
        help="куда писать клипы (по умолчанию clips)",
    )
    render.add_argument("--limit", type=int, default=None, help="сделать только первые N шотов")
    render.add_argument(
        "--live",
        action="store_true",
        help="платный рендер (ещё не подключён — вернёт отказ)",
    )
    render.add_argument(
        "--no-write",
        dest="write_back",
        action="store_false",
        help="не обновлять статусы в раскадровке",
    )

    subtitles = sub.add_parser(
        "subtitles",
        help="собрать SRT из реплик раскадровки",
        description="Тайминги считаются по порядку шотов, без ручной вёрстки.",
    )
    subtitles.add_argument("path", nargs="+", type=Path, help="раскадровки")
    subtitles.add_argument(
        "--out",
        type=Path,
        default=Path("build/subtitles.srt"),
        help="куда писать SRT (по умолчанию build/subtitles.srt)",
    )

    assembler = sub.add_parser(
        "assemble",
        help="собрать фильм из клипов",
        description="Склейка по порядку раскадровки, титры, музыка, отчёт ok/missing.",
    )
    assembler.add_argument("path", nargs="+", type=Path, help="раскадровки")
    assembler.add_argument(
        "--clips",
        type=Path,
        default=Path("clips"),
        help="каталог клипов (по умолчанию clips)",
    )
    assembler.add_argument(
        "--out",
        type=Path,
        default=Path("build/film.mp4"),
        help="итоговый файл (по умолчанию build/film.mp4)",
    )
    assembler.add_argument(
        "--report",
        type=Path,
        default=Path("build/report.json"),
        help="отчёт о сборке (по умолчанию build/report.json)",
    )
    assembler.add_argument("--title", default=None, help="титр на первых 4 секундах")
    assembler.add_argument("--music", type=Path, default=None, help="музыкальная подложка")
    assembler.add_argument(
        "--subtitles",
        choices=("soft", "burn"),
        default=None,
        help="собрать SRT из раскадровки и вшить: soft — дорожка, burn — вжигание",
    )
    assembler.add_argument(
        "--allow-missing",
        action="store_true",
        help="собирать из готовых клипов, пропуски записать в отчёт",
    )
    return parser


def cmd_validate(paths: list[Path], quiet: bool = False) -> int:
    try:
        validator = make_validator()
    except SchemaNotFound as exc:
        print(f"схема: {exc}", file=sys.stderr)
        return 2

    total = 0
    failed = 0
    for target in paths:
        try:
            files = list(iter_candidates(target))
        except FileNotFoundError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            failed += 1
            continue

        if not files:
            print(f"{target}: нет *.json", file=sys.stderr)
            failed += 1
            continue

        for file in files:
            total += 1
            try:
                data = read_document(file)
            except (json.JSONDecodeError, yaml.YAMLError) as exc:
                position = getattr(exc, "lineno", None) or getattr(
                    getattr(exc, "problem_mark", None), "line", 0
                ) + 1
                print(
                    f"{file}:{position}: невалидный документ — {exc}",
                    file=sys.stderr,
                )
                failed += 1
                continue

            errors = validate_document(data, validator)
            if errors:
                failed += 1
                for error in errors:
                    print(f"{file}: {describe(error)}", file=sys.stderr)
                continue

            # Схема прошла — грузим в модели, чтобы поймать расхождение контракта и кода.
            try:
                board = Storyboard.model_validate(data)
            except PydanticValidationError as exc:
                failed += 1
                for detail in exc.errors():
                    loc = ".".join(str(part) for part in detail["loc"])
                    print(f"{file}: {loc}: {detail['msg']}", file=sys.stderr)
                continue

            if not quiet:
                shots = len(board.project.shots)
                print(
                    f"{file}: OK — глав {len(board.project.chapters)}, "
                    f"шотов {shots}, {sum(s.duration_s for s in board.project.shots):.1f} с",
                    flush=True,
                )

    if failed:
        print(f"провалено {failed} из {total}", file=sys.stderr)
        return 1
    return 0


def cmd_import(path: Path, out_dir: Path, quiet: bool = False, normalize: bool = True) -> int:
    try:
        book = import_book(path)
    except (ImportError_, FileNotFoundError) as exc:
        print(f"импорт: {exc}", file=sys.stderr)
        return 1

    payload = write_book(book, out_dir, normalize=normalize)
    if not quiet:
        noise_note = (
            " — убран служебный текст"
            if payload["total_words"] < payload["total_words_raw"]
            else ""
        )
        print(
            f"{path.name}: «{payload['title']}» — глав {len(book.chapters)}, "
            f"слов {payload['total_words_raw']} → {payload['total_words']} "
            f"({payload['word_delta_pct']:+.2f} %{noise_note}), файлы в {out_dir}/",
            flush=True,
        )
        for chapter in payload["chapters"]:
            print(
                f"  {chapter['id']}.md  {chapter['title']}  (слов: {chapter['words']})",
                flush=True,
            )
        for warning in payload["warnings"]:
            print(f"  ! {warning}", file=sys.stderr)
    return 0


def _validate_board(data: object) -> list[str]:
    """Схема, затем модели — возвращает человеческие строки ошибок."""
    problems: list[str] = []
    errors = validate_document(data, make_validator())
    problems.extend(describe(error) for error in errors)
    if problems:
        return problems
    try:
        Storyboard.model_validate(data)
    except PydanticValidationError as exc:
        for detail in exc.errors():
            loc = ".".join(str(part) for part in detail["loc"])
            problems.append(f"{loc}: {detail['msg']}")
    return problems


def _run_hermes(prompt: str, timeout: int = 300) -> str:
    """Один вызов Hermes в режиме one-shot. Отдельная функция — её подменяют тесты."""
    binary = shutil.which("hermes") or "hermes"
    completed = subprocess.run(  # noqa: S603 - путь берём из PATH, аргументы списком
        [binary, "-z", prompt],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"hermes завершился с кодом {completed.returncode}: "
            f"{(completed.stderr or completed.stdout).strip()[:300]}"
        )
    return completed.stdout


def _answer_from_model(prompt: str) -> tuple[dict | None, list[str]]:
    """Две попытки: вторая — с текстом ошибок валидатора в промте."""
    text = _run_hermes(prompt)
    try:
        data = parse_answer(text)
    except AnswerError as exc:
        data, problems = None, [str(exc)]
    else:
        problems = _validate_board(data)
        if not problems:
            return data, []

    retry_prompt = (
        f"{prompt}\n\nПредыдущий ответ невалиден:\n"
        + "\n".join(f"- {problem}" for problem in problems)
        + "\nВерни исправленный документ целиком, только YAML."
    )
    text = _run_hermes(retry_prompt)
    try:
        data = parse_answer(text)
    except AnswerError as exc:
        return None, [str(exc)]
    problems = _validate_board(data)
    return (data, []) if not problems else (None, problems)


def cmd_plan(
    chapter: str,
    chapters_dir: Path = Path("chapters"),
    out_dir: Path = Path("scenes"),
    briefs_dir: Path = Path("briefs"),
    mode: str = "draft",
    answer: Path | None = None,
    quiet: bool = False,
    force: bool = False,
) -> int:
    source = Path(chapter)
    if not source.exists():
        source = chapters_dir / f"{chapter}.md"
    if not source.exists():
        print(f"глава не найдена: {chapter} (искал {source})", file=sys.stderr)
        return 1

    try:
        parsed = read_chapter_file(source)
    except OSError as exc:
        print(f"не читается {source}: {exc}", file=sys.stderr)
        return 1

    if mode == "brief":
        brief_path = briefs_dir / f"{parsed.id}.md"
        brief_path.parent.mkdir(parents=True, exist_ok=True)
        brief_path.write_text(build_brief(parsed), encoding="utf-8")
        if not quiet:
            print(f"бриф: {brief_path} ({len(parsed.text.split())} слов главы)", flush=True)
        return 0

    if mode == "from":
        if answer is None:
            print("нужен файл с ответом модели: --from <файл>", file=sys.stderr)
            return 1
        try:
            data = parse_answer(answer.read_text(encoding="utf-8"))
        except (OSError, AnswerError) as exc:
            print(f"ответ не разобран: {exc}", file=sys.stderr)
            return 1
        problems = _validate_board(data)
        if problems:
            for problem in problems:
                print(f"  {problem}", file=sys.stderr)
            print("ответ не прошёл валидацию, файл не записан", file=sys.stderr)
            return 1
    elif mode == "via":
        try:
            data, problems = _answer_from_model(build_brief(parsed))
        except (RuntimeError, subprocess.SubprocessError) as exc:
            print(f"модель недоступна: {exc}", file=sys.stderr)
            return 1
        if data is None:
            for problem in problems:
                print(f"  {problem}", file=sys.stderr)
            print("модель дважды вернула невалидный ответ, файл не записан", file=sys.stderr)
            return 1
    else:
        data = draft_storyboard(parsed)

    balance = overspend(data, parsed)
    if balance["exceeds"]:
        message = (
            f"{parsed.id}: перебор по секундам — {balance['actual_seconds']:.0f} с "
            f"при прогнозе {balance['predicted_seconds']:.0f} с "
            f"(×{balance['ratio']:.2f}, порог ×{OVERSPEND_FACTOR:g})."
        )
        if not force:
            print(f"{message} Файл не записан, добавь --force чтобы сохранить.", file=sys.stderr)
            return 1
        print(f"{message} Записываю по --force.", file=sys.stderr)

    target = out_dir / f"{parsed.id}.yaml"
    write_scene_file(data, target)

    problems = _validate_board(read_document(target))
    if problems:
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        print(f"записанный файл не прошёл валидацию: {target}", file=sys.stderr)
        return 1

    if not quiet:
        info = summarize(data)
        engines = ", ".join(f"{name} {seconds:.0f}с" for name, seconds in info["by_engine"].items())
        print(
            f"{target}: сцен {info['scenes']}, шотов {info['shots']}, "
            f"{info['seconds']:.1f} с ({engines}); Veo {info['veo_seconds']:.0f} с = "
            f"{info['veo_cost_usd']:.2f} $",
            flush=True,
        )
    return 0


def cmd_cost(
    paths: list[Path],
    retries: float = 1.5,
    as_json: bool = False,
    with_llm: bool = True,
) -> int:
    try:
        prices = load_prices()
    except PricesError as exc:
        print(f"цены: {exc}", file=sys.stderr)
        return 2

    totals = {"render_usd": 0.0, "expected_usd": 0.0, "pessimistic_usd": 0.0}
    merged_lines: dict[str, dict[str, float]] = {}
    files = 0

    for target in paths:
        try:
            candidates = list(iter_candidates(target))
        except FileNotFoundError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            return 1
        for file in candidates:
            data = read_document(file)
            problems = _validate_board(data)
            if problems:
                for problem in problems:
                    print(f"{file}: {problem}", file=sys.stderr)
                return 1

            board = Storyboard.model_validate(data)
            estimate_ = estimate(board, prices, retry_factor=retries, with_llm=with_llm)
            files += 1

            if not as_json:
                print(f"\n{file}", flush=True)
                print(format_estimate(estimate_), flush=True)

            totals["render_usd"] += estimate_.render_usd
            totals["expected_usd"] += estimate_.expected_usd
            totals["pessimistic_usd"] += estimate_.pessimistic_usd
            for engine, line in estimate_.lines.items():
                bucket = merged_lines.setdefault(engine, {"shots": 0, "seconds": 0.0, "usd": 0.0})
                bucket["shots"] += line.shots
                bucket["seconds"] += line.seconds
                bucket["usd"] += line.usd

    if files == 0:
        print("нет файлов для расчёта", file=sys.stderr)
        return 1

    if as_json:
        print(
            json.dumps(
                {
                    "files": files,
                    "currency": prices.currency,
                    "prices_checked_at": prices.checked_at,
                    "lines": merged_lines,
                    "totals": {key: round(value, 2) for key, value in totals.items()},
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif files > 1:
        print(f"\nвсего по {files} файлам: {totals['expected_usd']:.2f} $ "
              f"(запас {totals['pessimistic_usd']:.2f} $)", flush=True)

    return 0


def cmd_forecast(
    book_path: Path,
    report_path: Path = Path("build/cost-report.md"),
    scenes_dir: Path = Path("scenes"),
    seconds_per_1000: float = SECONDS_PER_1000_WORDS,
    shot_seconds: float = SHOT_SECONDS,
) -> int:
    chapters_dir = book_path if book_path.is_dir() else book_path.parent
    try:
        book = load_book(chapters_dir)
        prices = load_prices()
    except (ForecastError, PricesError) as exc:
        print(f"прогноз: {exc}", file=sys.stderr)
        return 1

    forecast = forecast_book(
        book,
        prices,
        seconds_per_1000=seconds_per_1000,
        shot_seconds=shot_seconds,
    )
    comparison = compare_with_scene(forecast, scenes_dir)
    report = render_report(forecast, comparison)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")

    print(
        f"Глав: {len(forecast.chapters)}, слов: {forecast.words}, "
        f"{forecast.seconds / 60:.1f} мин экрана",
        flush=True,
    )
    for label, share in SCENARIOS.values():
        totals = forecast.scenario_total(share)
        print(
            f"  {label:26} {totals['shots']:5} шотов, "
            f"Veo {totals['veo_seconds']:6.0f} с = {totals['total_usd']:8.2f} $",
            flush=True,
        )
    if comparison:
        print(
            f"  сверка с {comparison['chapter_id']}: прогноз "
            f"{comparison['predicted_seconds']:.0f} с, факт {comparison['actual_seconds']:.0f} с "
            f"({comparison['delta_pct']:+.1f} %)",
            flush=True,
        )
    print(f"отчёт: {report_path}", flush=True)
    return 0


def _merge_estimates(paths: list[Path], prices, with_llm: bool = True) -> Estimate:
    """Смета по нескольким раскадровкам как по одной книге."""
    boards: list[Storyboard] = []
    for target in paths:
        for file in iter_candidates(target):
            board = Storyboard.model_validate(read_document(file))
            boards.append(board)
    if not boards:
        raise ValueError("нет раскадровок для расчёта")

    merged = Estimate(currency=prices.currency)
    for board in boards:
        part = estimate(board, prices, with_llm=with_llm)
        merged.llm_chapters += part.llm_chapters
        merged.llm_usd = round(merged.llm_usd + part.llm_usd, 2)
        for engine, line in part.lines.items():
            bucket = merged.lines.setdefault(engine, LineItem(engine=engine))
            bucket.shots += line.shots
            bucket.seconds += line.seconds
            bucket.usd += line.usd
            bucket.priced = bucket.priced and line.priced
    return merged


def cmd_budget(action: str, paths: list[Path] | None = None, **kwargs) -> int:
    if action == "record":
        prices = load_prices()
        seconds = float(kwargs["seconds"])
        usd = kwargs.get("usd")
        if usd is None:
            engine = kwargs.get("engine", "veo")
            rate = prices.veo.with_audio_per_second if engine == "veo" else 0.0
            usd = round(seconds * rate, 2)
        ledger = record_spend(
            kwargs["ledger"],
            shot_id=kwargs["shot"],
            engine=kwargs.get("engine", "veo"),
            seconds=seconds,
            usd=float(usd),
        )
        print(
            f"записано: {kwargs['shot']} {seconds:g} с = {float(usd):.2f} $, "
            f"всего в журнале {ledger.total_usd:.2f} $",
            flush=True,
        )
        return 0

    paths = paths or []
    try:
        prices = load_prices()
        current = _merge_estimates(paths, prices)
    except (PricesError, ValueError, PydanticValidationError) as exc:
        print(f"бюджет: {exc}", file=sys.stderr)
        return 1

    settings = load_settings()
    if action == "check":
        try:
            verdict = check_budget(current, settings)
        except BudgetError as exc:
            print(f"отказ: {exc}", file=sys.stderr)
            return 1
        marker = "внимание: близко к лимиту" if verdict["warning"] else "в пределах лимита"
        print(
            f"смета {verdict['expected_usd']:.2f} $ из {verdict['limit_usd']:.2f} $ "
            f"(запас {verdict['pessimistic_usd']:.2f} $) — {marker}",
            flush=True,
        )
        return 0

    ledger = load_ledger(kwargs["ledger"])
    report = compare_plan_and_actual(current, ledger)
    write_actual_report(report, kwargs["out"])
    print(
        f"план {report['plan_usd']:.2f} $, факт {report['actual_usd']:.2f} $, "
        f"разница {report['delta_usd']:+.2f} $ → {kwargs['out']}",
        flush=True,
    )
    for engine, line in report["engines"].items():
        print(
            f"  {engine:9} план {line['plan_usd']:8.2f} $ / факт {line['actual_usd']:8.2f} $ "
            f"({line['plan_shots']} → {line['actual_shots']} шотов)",
            flush=True,
        )
    return 0


def cmd_render(
    paths: list[Path],
    clips_dir: Path = Path("clips"),
    limit: int | None = None,
    dry_run: bool = True,
    write_back: bool = True,
) -> int:
    try:
        prices = load_prices()
    except PricesError as exc:
        print(f"цены: {exc}", file=sys.stderr)
        return 2

    files: list[Path] = []
    for target in paths:
        try:
            files.extend(iter_candidates(target))
        except FileNotFoundError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            return 1
    if not files:
        print("нет раскадровок для рендера", file=sys.stderr)
        return 1

    if not dry_run:
        print(
            "живой рендер ещё не подключён: доступны только заглушки (уберите --live)",
            file=sys.stderr,
        )
        return 2

    total_rendered = 0
    total_failed = 0
    total_seconds = 0.0
    for file in files:
        data = read_document(file)
        problems = _validate_board(data)
        if problems:
            for problem in problems:
                print(f"{file}: {problem}", file=sys.stderr)
            return 1
        board = Storyboard.model_validate(data)

        try:
            summary = render_board(board, clips_dir, prices, limit=limit, dry_run=dry_run)
        except RenderError as exc:
            print(f"рендер: {exc}", file=sys.stderr)
            return 2
        total_rendered += len(summary.rendered)
        total_failed += len(summary.failed)
        total_seconds += summary.total_seconds

        print(
            f"{file.name}: клипов {len(summary.rendered)}, ошибок {len(summary.failed)}, "
            f"{summary.total_seconds:.1f} с видео за {summary.elapsed:.1f} с работы",
            flush=True,
        )
        for item in summary.failed:
            print(f"  ! {item.shot_id}: {item.error}", file=sys.stderr)

        if write_back and summary.rendered:
            updated = apply_results(board, summary.results, prices)
            write_scene_file(updated, file)

    print(
        f"итого: {total_rendered} клипов, {total_failed} ошибок, {total_seconds:.1f} с "
        f"в {clips_dir}/",
        flush=True,
    )
    return 0 if total_failed == 0 else 1


def cmd_subtitles(paths: list[Path], out: Path = Path("build/subtitles.srt")) -> int:
    files: list[Path] = []
    for target in paths:
        try:
            files.extend(iter_candidates(target))
        except FileNotFoundError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            return 1
    if not files:
        print("нет раскадровок для субтитров", file=sys.stderr)
        return 1

    all_cues = []
    for file in files:
        data = read_document(file)
        problems = _validate_board(data)
        if problems:
            for problem in problems:
                print(f"{file}: {problem}", file=sys.stderr)
            return 1
        board = Storyboard.model_validate(data)
        cues = build_cues(board)
        all_cues.extend(cues)
        timing = check_timing(cues, board)
        for problem in timing:
            print(f"  ! {problem}", file=sys.stderr)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_srt(all_cues), encoding="utf-8")
    print(f"{out}: реплик {len(all_cues)}", flush=True)
    return 0


def cmd_assemble(
    paths: list[Path],
    clips_dir: Path = Path("clips"),
    output: Path = Path("build/film.mp4"),
    report_path: Path = Path("build/report.json"),
    title: str | None = None,
    music: Path | None = None,
    subtitles: str | None = None,
    allow_missing: bool = False,
) -> int:
    files: list[Path] = []
    for target in paths:
        try:
            files.extend(iter_candidates(target))
        except FileNotFoundError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            return 1
    if not files:
        print("нет раскадровок для сборки", file=sys.stderr)
        return 1

    for file in files:
        data = read_document(file)
        problems = _validate_board(data)
        if problems:
            for problem in problems:
                print(f"{file}: {problem}", file=sys.stderr)
            return 1
        board = Storyboard.model_validate(data)

        subs_path: Path | None = None
        if subtitles:
            from btf.subtitles import write_srt

            subs_path, cues = write_srt(board, report_path.parent / "subtitles.srt")
            if not cues:
                print("в раскадровке нет реплик — субтитры не добавляю", file=sys.stderr)
                subs_path = None

        try:
            report = assemble_board(
                board,
                clips_dir,
                output,
                report_path,
                title=title,
                music=music,
                subtitles=subs_path,
                subtitle_mode=subtitles or "soft",
                allow_missing=allow_missing,
            )
        except AssembleError as exc:
            print(f"сборка: {exc}", file=sys.stderr)
            return 1

        print(
            f"{output}: {report.actual_seconds:.1f} с при плане "
            f"{report.expected_seconds:.1f} с (разница {report.delta_seconds:+.2f} с, "
            f"{'в допуске' if report.within_tolerance else 'вне допуска'}), "
            f"клипов {len(report.ok)}, пропусков {len(report.missing)}",
            flush=True,
        )
        if report.missing:
            print(
                f"  пропущены: {', '.join(clip.shot_id for clip in report.missing)}",
                file=sys.stderr,
            )
        print(f"  отчёт: {report_path}", flush=True)

    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "validate":
        return cmd_validate(args.path, quiet=args.quiet)
    if args.command == "import":
        return cmd_import(args.path, args.out, normalize=args.normalize)
    if args.command == "plan":
        mode = "brief" if args.brief else "via" if args.via else "from" if args.answer else "draft"
        return cmd_plan(
            args.chapter,
            chapters_dir=args.chapters,
            out_dir=args.out,
            briefs_dir=args.briefs,
            mode=mode,
            answer=args.answer,
            quiet=args.quiet,
            force=args.force,
        )
    if args.command == "cost":
        return cmd_cost(
            args.path,
            retries=args.retries,
            as_json=args.json,
            with_llm=not args.no_llm,
        )
    if args.command == "forecast":
        return cmd_forecast(
            args.book,
            report_path=args.report,
            scenes_dir=args.scenes,
            seconds_per_1000=args.seconds_per_1000,
            shot_seconds=args.shot_seconds,
        )
    if args.command == "budget":
        if args.budget_command == "record":
            return cmd_budget(
                "record",
                shot=args.shot,
                engine=args.engine,
                seconds=args.seconds,
                usd=args.usd,
                ledger=args.ledger,
            )
        if args.budget_command == "check":
            return cmd_budget("check", args.path)
        return cmd_budget("report", args.path, ledger=args.ledger, out=args.out)
    if args.command == "render":
        return cmd_render(
            args.path,
            clips_dir=args.clips,
            limit=args.limit,
            dry_run=not args.live,
            write_back=args.write_back,
        )
    if args.command == "subtitles":
        return cmd_subtitles(args.path, out=args.out)
    if args.command == "assemble":
        return cmd_assemble(
            args.path,
            clips_dir=args.clips,
            output=args.out,
            report_path=args.report,
            title=args.title,
            music=args.music,
            subtitles=args.subtitles,
            allow_missing=args.allow_missing,
        )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
