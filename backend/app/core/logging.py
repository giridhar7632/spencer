"""Structured JSON logging with a redaction processor.

Logs carry counts and IDs, never financial content, credentials or personal data.
"""

import logging
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

REDACTED = "[REDACTED]"

# Keys whose values must never reach a log line (matched case-insensitively).
SENSITIVE_KEYS = frozenset(
    {
        "description",
        "notes",
        "note",
        "transcript",
        "email",
        "authorization",
        "token",
        "access_token",
        "refresh_token",
        "password",
        "secret",
        "api_key",
        "apikey",
        "cookie",
        "set-cookie",
        "raw",
        "payload",
        "data",
        "body",
    }
)
# Any key starting with one of these is also redacted (amount, amount_paise, ...).
SENSITIVE_PREFIXES = ("amount", "balance")


def _is_sensitive(key: str) -> bool:
    lowered = key.lower()
    return lowered in SENSITIVE_KEYS or lowered.startswith(SENSITIVE_PREFIXES)


def redact(value: Any, max_len: int, *, key: str | None = None) -> Any:
    """Return a copy of ``value`` with sensitive keys masked and long strings truncated."""
    if key is not None and _is_sensitive(key):
        return REDACTED
    if isinstance(value, Mapping):
        return {str(k): redact(v, max_len, key=str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [redact(v, max_len) for v in value]
    if isinstance(value, str) and len(value) > max_len:
        return value[:max_len] + f"...[truncated {len(value) - max_len} chars]"
    return value


def make_redaction_processor(max_len: int = 256) -> structlog.typing.Processor:
    def processor(
        _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        # Never touch the event name itself; redact everything else.
        event = event_dict.get("event")
        redacted = {k: redact(v, max_len, key=k) for k, v in event_dict.items() if k != "event"}
        if event is not None:
            redacted["event"] = event
        return redacted

    return processor


class _StdoutHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Writes to whatever sys.stdout currently is (survives stream swaps, e.g. in tests)."""

    def __init__(self) -> None:
        super().__init__()

    @property
    def stream(self) -> Any:
        return sys.stdout

    @stream.setter
    def stream(self, _value: Any) -> None:
        pass


def configure_logging(level: str = "INFO", max_string_length: int = 256) -> None:
    shared: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.format_exc_info,
        make_redaction_processor(max_string_length),
    ]
    structlog.configure(
        processors=[*shared, structlog.processors.JSONRenderer()],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        logger_factory=structlog.PrintLoggerFactory(),  # resolves sys.stdout at call time
        cache_logger_on_first_use=False,
    )
    # Route stdlib loggers (uvicorn, sqlalchemy, alembic) through the same level.
    logging.basicConfig(level=level, handlers=[_StdoutHandler()], format="%(message)s", force=True)
    logging.getLogger("uvicorn.access").disabled = True  # replaced by our access log


def get_logger(name: str | None = None) -> structlog.typing.FilteringBoundLogger:
    return structlog.get_logger(name)  # type: ignore[no-any-return]
