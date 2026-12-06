"""Cron expressions: five fields as accepted by cronsim, or a macro; evaluated in an IANA time zone.

DST: a time inside the spring-forward gap runs right after the gap, a repeated autumn time runs once
(cronsim's behaviour, the same as Debian cron).
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cronsim import CronSim, CronSimError

MACROS = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}
MAX_LENGTH = 120


class CronError(ValueError):
    """Invalid expression or time zone (message is safe to show)."""


def expand(expr: str) -> str:
    text = " ".join(expr.split())
    return MACROS.get(text.lower(), text)


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise CronError(f"unknown time zone {name!r}") from None


def validate(expr: str) -> str:
    """Normalised expression (whitespace collapsed); ``CronError`` with the parser message otherwise."""
    text = " ".join((expr or "").split())
    if not text:
        raise CronError("empty cron expression")
    if len(text) > MAX_LENGTH:
        raise CronError(f"cron expression is longer than {MAX_LENGTH} characters")
    if text.startswith("@") and text.lower() not in MACROS:
        raise CronError(f"unknown macro {text!r} (use one of {', '.join(sorted(MACROS))})")
    try:
        CronSim(expand(text), datetime(2026, 1, 1, tzinfo=UTC))
    except CronSimError as exc:
        raise CronError(str(exc) or "invalid cron expression") from None
    return text


def next_runs(expr: str, timezone: str, after: datetime, count: int = 1) -> list[datetime]:
    """The next ``count`` run times strictly after ``after``, as UTC datetimes."""
    tz = zone(timezone)
    try:
        it = CronSim(expand(validate(expr)), after.astimezone(tz))
        out = []
        for _ in range(count):
            out.append(next(it).astimezone(UTC))
    except CronSimError as exc:
        raise CronError(str(exc) or "invalid cron expression") from None
    except StopIteration:
        pass
    return out


def next_after(expr: str, timezone: str, after: datetime) -> datetime | None:
    runs = next_runs(expr, timezone, after, 1)
    return runs[0] if runs else None
