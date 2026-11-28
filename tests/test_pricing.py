"""Цены и смета: каталог цен читается из файла, деньги считаются по секундам."""

import json
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.models import Storyboard
from btf.pricing import PricesError, estimate, format_estimate, load_prices

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "examples" / "reference" / "steklyannyy_sad.yaml"


def board_from_reference() -> Storyboard:
    return Storyboard.model_validate(yaml.safe_load(REFERENCE.read_text(encoding="utf-8")))


def test_prices_are_read_from_file() -> None:
    prices = load_prices()

    assert prices.currency == "USD"
    assert prices.veo.with_audio_per_second == 0.40
    assert prices.veo.without_audio_per_second == 0.20
    assert prices.veo.four_k_with_audio_per_second == 0.60
    assert prices.checked_at, "в каталоге должна быть дата сверки цен"


def test_eight_seconds_cost_320() -> None:
    prices = load_prices()

    assert prices.veo.rate(8) == pytest.approx(3.20)


def test_estimate_on_reference() -> None:
    board = board_from_reference()

    result = estimate(board, load_prices(), retry_factor=1.5)

    assert result.lines["veo"].seconds == 50.0
    assert result.lines["veo"].usd == pytest.approx(20.0)
    assert result.render_usd == pytest.approx(20.0)
    # модель посчитана за обе главы эталона
    assert result.llm_chapters == 2
    assert result.expected_usd == pytest.approx(20.0 + 2 * 0.02)
    assert result.pessimistic_usd == pytest.approx(30.0 + 0.04)


def test_remotion_and_blender_are_free_locally() -> None:
    board = board_from_reference()

    result = estimate(board, load_prices(), with_llm=False)

    assert result.lines["remotion"].usd == 0.0
    assert result.lines["blender"].usd == 0.0
    assert result.total_usd == pytest.approx(20.0)


def test_retry_factor_grows_pessimistic_estimate() -> None:
    board = board_from_reference()

    one = estimate(board, load_prices(), retry_factor=1.0, with_llm=False)
    double = estimate(board, load_prices(), retry_factor=2.0, with_llm=False)

    assert double.pessimistic_usd == pytest.approx(one.pessimistic_usd * 2)


def test_missing_price_is_reported_not_zeroed(tmp_path: Path) -> None:
    custom = tmp_path / "prices.yaml"
    custom.write_text(
        yaml.safe_dump(
            {
                "meta": {"currency": "USD", "checked_at": "2026-11-28"},
                "veo": {
                    "with_audio_per_second": 0.40,
                    "without_audio_per_second": 0.20,
                    "four_k_with_audio_per_second": 0.60,
                },
                "remotion": {"local_per_second": None},
                "blender": {"local_per_second": 0.0},
                "llm": {"per_chapter_usd": 0.0},
            }
        ),
        encoding="utf-8",
    )

    prices = load_prices(custom)
    result = estimate(board_from_reference(), prices, with_llm=False)

    assert "remotion" in result.unpriced


def test_broken_prices_raise(tmp_path: Path) -> None:
    broken = tmp_path / "prices.yaml"
    broken.write_text("veo: {with_audio_per_second: 0.4}\n", encoding="utf-8")

    with pytest.raises(PricesError, match="полного блока veo"):
        load_prices(broken)


def test_format_estimate_has_all_engines() -> None:
    text = format_estimate(estimate(board_from_reference(), load_prices()))

    for engine in ("veo", "remotion", "blender"):
        assert engine in text
    assert "20.0" in text


def test_cli_cost_on_reference(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["cost", str(REFERENCE)])

    captured = capsys.readouterr()
    assert code == 0
    assert "20.04" in captured.out
    assert "запас" in captured.out


def test_cli_cost_json(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["cost", str(REFERENCE), "--json", "--no-llm"])

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 0
    assert payload["totals"]["expected_usd"] == pytest.approx(20.0)
    assert payload["lines"]["veo"]["seconds"] == 50.0
    assert payload["prices_checked_at"]


def test_cli_cost_rejects_invalid_board(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "bad.yaml"
    broken.write_text(
        'schema_version: "1.0"\nproject: {id: bad, title: Плохо, book: {title: К}, '
        "chapters: []}\n",
        encoding="utf-8",
    )

    code = cli.main(["cost", str(broken)])

    assert code == 1
    assert "chapters" in capsys.readouterr().err


def test_cli_cost_without_prices_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BTF_PRICES", str(tmp_path / "нет.yaml"))

    code = cli.main(["cost", str(REFERENCE)])

    assert code == 2
    assert "цены" in capsys.readouterr().err
