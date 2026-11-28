"""CLI пайплайна. Пока одна команда: validate."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError as PydanticValidationError

from btf import __version__
from btf.importers import ImportError_, import_book, write_book
from btf.models import Storyboard
from btf.schema import (
    SchemaNotFound,
    describe,
    iter_candidates,
    make_validator,
    read_document,
    validate_document,
)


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


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "validate":
        return cmd_validate(args.path, quiet=args.quiet)
    if args.command == "import":
        return cmd_import(args.path, args.out, normalize=args.normalize)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
