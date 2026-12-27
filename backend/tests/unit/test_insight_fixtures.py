"""The shared insight fixtures. The phone (mobile/src/domain/insights.ts) runs the same files."""

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from app.modules.analytics.definitions import MonthFigures
from app.modules.reports.insights import CategoryAmount, InsightInputs, build_insights

FIXTURES = Path(__file__).resolve().parents[3] / "shared" / "fixtures" / "insights"
PATHS = sorted(FIXTURES.glob("*.json"))


def inputs(raw: dict[str, Any]) -> InsightInputs:
    return InsightInputs(
        **{
            **raw,
            "figures": MonthFigures(**raw["figures"]),
            "previous": MonthFigures(**raw["previous"]),
            "categories": [CategoryAmount(**c) for c in raw["categories"]],
            "previous_categories": [CategoryAmount(**c) for c in raw["previous_categories"]],
        }
    )


def test_fixtures_exist() -> None:
    assert len(PATHS) >= 5


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.stem)
def test_fixture(path: Path) -> None:
    fixture = json.loads(path.read_text())
    got = [asdict(i) for i in build_insights(inputs(fixture["input"]))]
    assert got == fixture["expected"]
