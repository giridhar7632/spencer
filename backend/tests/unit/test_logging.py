import json

import pytest
import structlog

from app.core.logging import REDACTED, configure_logging, redact


def test_sensitive_keys_are_redacted_case_insensitively() -> None:
    event = {"Description": "lunch at X", "NOTES": "n", "email": "a@b.c", "route": "/x"}
    out = redact(event, 256)
    assert out["Description"] == REDACTED
    assert out["NOTES"] == REDACTED
    assert out["email"] == REDACTED
    assert out["route"] == "/x"


@pytest.mark.parametrize("key", ["amount", "amount_paise", "Amount_Total", "balance_paise"])
def test_amount_and_balance_prefixes_are_redacted(key: str) -> None:
    assert redact({key: 45000}, 256)[key] == REDACTED


def test_redaction_is_recursive_through_dicts_and_lists() -> None:
    out = redact({"ops": [{"entity": "transaction", "payload": {"amount": 1}}]}, 256)
    assert out["ops"][0]["entity"] == "transaction"
    assert out["ops"][0]["payload"] == REDACTED


def test_long_strings_are_truncated() -> None:
    out = redact({"detail": "x" * 1000}, 100)
    assert out["detail"].startswith("x" * 100)
    assert "truncated 900 chars" in out["detail"]
    assert len(out["detail"]) < 200


def test_short_strings_and_numbers_pass_through() -> None:
    assert redact({"status": 200, "route": "/health"}, 256) == {"status": 200, "route": "/health"}


def test_redaction_does_not_mutate_input() -> None:
    original = {"amount": 5, "nested": {"notes": "hi"}}
    redact(original, 256)
    assert original == {"amount": 5, "nested": {"notes": "hi"}}


def test_end_to_end_log_line_is_json_without_sensitive_values(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", 256)
    structlog.get_logger("t").info(
        "tx_saved", user_id="u-1", amount_paise=45000, description="secret lunch", count=2
    )
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["event"] == "tx_saved"
    assert line["user_id"] == "u-1"
    assert line["count"] == 2
    assert line["amount_paise"] == REDACTED
    assert line["description"] == REDACTED
    assert "secret lunch" not in json.dumps(line)
    assert "45000" not in json.dumps(line)
    assert line["level"] == "info"
    assert "timestamp" in line
