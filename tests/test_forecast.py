"""Прогноз на книгу: слова → секунды → деньги по трём сценариям."""

import json
from pathlib import Path

import pytest
import yaml

import btf.cli as cli
from btf.forecast import (
    VEO_SHARE,
    ForecastError,
    compare_with_scene,
    forecast_book,
    load_book,
    render_report,
)
from btf.pricing import load_prices


@pytest.fixture
def book_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "chapters"
    directory.mkdir()
    payload = {
        "title": "Стеклянный сад",
        "chapters": [
            {"id": "glava_01", "number": 1, "title": "Дом у обрыва", "words": 2000},
            {"id": "glava_02", "number": 2, "title": "Стеклянный сад", "words": 3000},
        ],
    }
    (directory / "book.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return directory


def test_forecast_counts_seconds_from_words(book_dir: Path) -> None:
    forecast = forecast_book(load_book(book_dir), load_prices())

    assert forecast.words == 5000
    # 5000 слов × 72 с / 1000 = 360 с
    assert forecast.seconds == pytest.approx(360.0)
    assert [chapter.seconds for chapter in forecast.chapters] == [144.0, 216.0]
    assert [chapter.shots for chapter in forecast.chapters] == [21, 31]


def test_three_scenarios(book_dir: Path) -> None:
    forecast = forecast_book(load_book(book_dir), load_prices())

    all_veo = forecast.scenario_total(1.0)
    hybrid = forecast.scenario_total(VEO_SHARE)
    graphics = forecast.scenario_total(0.0)

    assert all_veo["veo_seconds"] == 360.0
    assert all_veo["render_usd"] == pytest.approx(144.0)  # 360 с × 0,40
    assert hybrid["veo_seconds"] == 216.0
    assert hybrid["render_usd"] == pytest.approx(86.4)
    assert graphics["render_usd"] == 0.0
    assert graphics["total_usd"] == pytest.approx(2 * 0.02)


def test_llm_goes_per_chapter(book_dir: Path) -> None:
    forecast = forecast_book(load_book(book_dir), load_prices())

    assert forecast.scenario_total(0.6)["llm_usd"] == pytest.approx(0.04)


def test_report_has_chapters_and_scenarios(book_dir: Path) -> None:
    forecast = forecast_book(load_book(book_dir), load_prices())

    report = render_report(forecast)

    assert "# Прогноз стоимости экранизации" in report
    assert "| Дом у обрыва | 2000 | 144 |" in report
    assert "только Veo" in report and "гибрид 60×40" in report
    assert "144.04 $" in report  # весь Veo плюс проход моделью


def test_compare_with_scene(book_dir: Path, tmp_path: Path) -> None:
    forecast = forecast_book(load_book(book_dir), load_prices())
    scenes = tmp_path / "scenes"
    scenes.mkdir()
    scene = {
        "schema_version": "1.0",
        "project": {
            "id": "sad",
            "title": "Стеклянный сад",
            "book": {"title": "Стеклянный сад", "language": "ru"},
            "chapters": [
                {
                    "id": "glava_01",
                    "number": 1,
                    "title": "Дом у обрыва",
                    "scenes": [
                        {
                            "id": "sc_01_01",
                            "order": 1,
                            "title": "Сцена",
                            "shots": [
                                {
                                    "id": "sh_01_01_01",
                                    "order": 1,
                                    "beat": "план",
                                    "engine": "veo",
                                    "duration_s": 8,
                                    "prompt": "shot",
                                    "status": "planned",
                                }
                            ],
                        }
                    ],
                }
            ],
        },
    }
    (scenes / "glava_01.yaml").write_text(
        yaml.safe_dump(scene, allow_unicode=True), encoding="utf-8"
    )

    comparison = compare_with_scene(forecast, scenes)

    assert comparison is not None
    assert comparison["predicted_seconds"] == 144.0
    assert comparison["actual_seconds"] == 8.0
    assert comparison["delta_seconds"] == -136.0
    assert comparison["predicted_shots"] == 21


def test_compare_without_scenes_is_none(book_dir: Path, tmp_path: Path) -> None:
    forecast = forecast_book(load_book(book_dir), load_prices())

    assert compare_with_scene(forecast, tmp_path / "нет-такого") is None


def test_missing_book_json_raises(tmp_path: Path) -> None:
    with pytest.raises(ForecastError, match="btf import"):
        load_book(tmp_path)


def test_cli_forecast_writes_report(
    book_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report_path = tmp_path / "build" / "cost-report.md"

    code = cli.main(
        [
            "forecast",
            str(book_dir),
            "--report",
            str(report_path),
            "--scenes",
            str(tmp_path / "none"),
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert report_path.exists()
    assert "только Veo" in captured.out
    assert "гибрид" in captured.out
    assert "отчёт:" in captured.out
    text = report_path.read_text(encoding="utf-8")
    assert "Глав: 2" in text
    assert "| Дом у обрыва | 2000 | 144 | 21 |" in text


def test_cli_forecast_without_book(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["forecast", str(tmp_path), "--report", str(tmp_path / "r.md")])

    assert code == 1
    assert "прогноз" in capsys.readouterr().err
