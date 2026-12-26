"""Recurrence math against the shared fixtures (the phone runs the same files) and by hand."""

import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.modules.recurring.schedule import (
    OCCURRENCE_NAMESPACE,
    Schedule,
    next_occurrence,
    occurrence_id,
    occurrences,
)

FIXTURES = Path(__file__).resolve().parents[3] / "shared" / "fixtures" / "recurrence"


def schedule(rule: dict[str, Any]) -> Schedule:
    end = rule.get("end_on")
    return Schedule(
        rule["frequency"],
        date.fromisoformat(rule["start_on"]),
        rule.get("day_of_month"),
        date.fromisoformat(end) if end else None,
    )


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("0*.json")), ids=lambda p: p.stem)
def test_shared_fixture(path: Path) -> None:
    fixture = json.loads(path.read_text())
    rule = schedule(fixture["rule"])
    for window in fixture["windows"]:
        got = [
            d.isoformat()
            for d in occurrences(
                rule,
                date.fromisoformat(window["from"]),
                date.fromisoformat(window["to"]),
                window.get("cap", 400),
            )
        ]
        if "expected" in window:
            assert got == window["expected"]
        else:
            assert (len(got), got[0], got[-1]) == (
                window["expected_count"],
                window["expected_first"],
                window["expected_last"],
            )
    for case in fixture["next"]:
        assert (
            next_occurrence(rule, date.fromisoformat(case["after"])).isoformat() == case["expected"]
        )


def test_shared_ids() -> None:
    fixture = json.loads((FIXTURES / "ids.json").read_text())
    assert fixture["namespace"] == str(OCCURRENCE_NAMESPACE)
    for case in fixture["ids"]:
        got = occurrence_id(uuid.UUID(case["rule_id"]), date.fromisoformat(case["on"]))
        assert str(got) == case["id"]


def test_day_31_never_drifts() -> None:
    rule = Schedule("MONTHLY", date(2028, 1, 1), 31)
    got = occurrences(rule, date(2028, 1, 1), date(2028, 5, 31))
    assert got == [
        date(2028, 1, 31),
        date(2028, 2, 29),
        date(2028, 3, 31),
        date(2028, 4, 30),
        date(2028, 5, 31),
    ]


def test_feb_29_in_common_and_leap_years() -> None:
    rule = Schedule("MONTHLY", date(2027, 1, 1), 29)
    assert next_occurrence(rule, date(2027, 2, 1)) == date(2027, 2, 28)
    assert next_occurrence(rule, date(2028, 2, 1)) == date(2028, 2, 29)


def test_daily_catch_up_keeps_the_latest_400() -> None:
    rule = Schedule("DAILY", date(2025, 1, 1))
    got = occurrences(rule, date(2025, 1, 1), date(2026, 12, 31))
    assert len(got) == 400 and got[-1] == date(2026, 12, 31)


def test_occurrence_id_is_stable_and_distinct() -> None:
    rule = uuid.UUID("01a2b197-9549-70ff-b6d9-963fae49d189")
    assert occurrence_id(rule, date(2026, 8, 5)) == occurrence_id(rule, date(2026, 8, 5))
    assert occurrence_id(rule, date(2026, 8, 5)) != occurrence_id(rule, date(2026, 9, 5))


def test_monthly_needs_a_day() -> None:
    with pytest.raises(ValueError):
        next_occurrence(Schedule("MONTHLY", date(2026, 1, 1)), date(2026, 1, 1))
