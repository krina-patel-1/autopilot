"""Repeat rules: decide whether a routine is due on a given date.

Pure date logic, no database. A rule is a small dict, as written in config.yaml:

    {"type": "daily"}
    {"type": "weekly", "weekdays": ["mon", "thu"]}   # or weekday: fri
    {"type": "monthly", "day": 31}            # clamped to the month's last day
    {"type": "yearly", "month": 4, "day": 15}  # Feb 29 falls on Feb 28 in common years
    {"type": "every_n_days", "n": 3, "anchor": "2026-01-01"}
"""

from __future__ import annotations

import calendar
from collections.abc import Iterator
from datetime import date, timedelta

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class InvalidRule(ValueError):
    pass


def _int(rule: dict, key: str, low: int, high: int | None = None) -> int:
    value = rule.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidRule(f"'{key}' must be a whole number, got {value!r}")
    if value < low or (high is not None and value > high):
        bounds = f"{low} to {high}" if high is not None else f"at least {low}"
        raise InvalidRule(f"'{key}' must be {bounds}, got {value}")
    return value


def _anchor(rule: dict) -> date:
    raw = rule.get("anchor")
    if isinstance(raw, date):
        return raw
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        raise InvalidRule(f"'anchor' must be a date like 2026-01-31, got {raw!r}") from None


def validate_rule(rule: dict) -> dict:
    """Return a normalised, JSON-safe copy of the rule, or raise InvalidRule."""
    if not isinstance(rule, dict):
        raise InvalidRule(f"repeat rule must be a mapping, got {rule!r}")
    kind = rule.get("type")
    if kind == "daily":
        return {"type": "daily"}
    if kind == "weekly":
        raw = rule.get("weekdays", rule.get("weekday"))
        days = raw if isinstance(raw, list) else [raw]
        picked = {str(day).lower()[:3] for day in days}
        if not picked or not picked <= set(WEEKDAYS):
            raise InvalidRule(f"weekly needs weekdays from {WEEKDAYS}, got {raw!r}")
        return {"type": "weekly", "weekdays": [d for d in WEEKDAYS if d in picked]}
    if kind == "monthly":
        return {"type": "monthly", "day": _int(rule, "day", 1, 31)}
    if kind == "yearly":
        month = _int(rule, "month", 1, 12)
        day = _int(rule, "day", 1, calendar.monthrange(2024, month)[1])  # 2024: leap year
        return {"type": "yearly", "month": month, "day": day}
    if kind == "every_n_days":
        return {
            "type": "every_n_days",
            "n": _int(rule, "n", 1),
            "anchor": _anchor(rule).isoformat(),
        }
    raise InvalidRule(f"unknown repeat type {kind!r}")


def _weekdays(rule: dict) -> list[str]:
    # Rows saved before several weekdays were allowed hold a single "weekday".
    return rule.get("weekdays") or [rule["weekday"]]


def _clamped_day(year: int, month: int, day: int) -> int:
    return min(day, calendar.monthrange(year, month)[1])


def is_due(rule: dict, on: date) -> bool:
    kind = rule["type"]
    if kind == "daily":
        return True
    if kind == "weekly":
        return WEEKDAYS[on.weekday()] in _weekdays(rule)
    if kind == "monthly":
        return on.day == _clamped_day(on.year, on.month, rule["day"])
    if kind == "yearly":
        return on.month == rule["month"] and on.day == _clamped_day(
            on.year, on.month, rule["day"]
        )
    if kind == "every_n_days":
        delta = (on - date.fromisoformat(rule["anchor"])).days
        return delta >= 0 and delta % rule["n"] == 0
    raise InvalidRule(f"unknown repeat type {kind!r}")


def due_dates(rule: dict, start: date, end: date) -> Iterator[date]:
    """Every date the rule is due on, from start to end inclusive."""
    day = start
    while day <= end:
        if is_due(rule, day):
            yield day
        day += timedelta(days=1)


def describe(rule: dict) -> str:
    kind = rule["type"]
    if kind == "daily":
        return "every day"
    if kind == "weekly":
        return "every " + ", ".join(
            calendar.day_abbr[WEEKDAYS.index(day)] for day in _weekdays(rule)
        )
    if kind == "monthly":
        return f"monthly on day {rule['day']}"
    if kind == "yearly":
        return f"yearly on {calendar.month_abbr[rule['month']]} {rule['day']}"
    return f"every {rule['n']} days"
