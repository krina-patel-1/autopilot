"""Lift log and progression.

One entry per exercise per day: the weight used and the reps reached on every set.
The next-session suggestion follows double progression: add reps inside the target
range first, then add weight once the top of the range is reached.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import LiftLog

PATTERN = re.compile(
    r"^(?P<name>.+?)\s+(?P<sets>\d+)\s*x\s*(?P<reps>AMRAP|\d+(?:\s*-\s*\d+)?)\b", re.I
)
DEFAULTS = {"unit": "lb", "increase": 5, "long_break_days": 21}


@dataclass(frozen=True)
class Target:
    """What the program asks for, read from a line like 'Squat 4x6-10'."""

    name: str
    sets: int
    low: int | None   # None for AMRAP: logged, but no rep target to progress against
    high: int | None

    @property
    def key(self) -> str:
        return self.name.lower()


def parse(line: str) -> Target | None:
    """None for lines with no sets x reps, such as 'Stretches' or '50 crunches'."""
    match = PATTERN.match(line.strip())
    if not match:
        return None
    reps = match["reps"].replace(" ", "")
    if reps.upper() == "AMRAP":
        low = high = None
    else:
        low, _, high = reps.partition("-")
        low, high = int(low), int(high or low)
        if high < low:
            return None
    return Target(match["name"].strip(), int(match["sets"]), low, high)


def settings(program: dict | None) -> dict:
    merged = {**DEFAULTS, **((program or {}).get("progression") or {})}
    return merged


def log(session: Session, user_id: int, day: date, target: Target, weight: float,
        reps: int) -> LiftLog:
    """Save (or correct) the day's entry for one exercise."""
    if not (0 <= weight <= 2000 and 0 < reps <= 500):
        raise ValueError("weight or reps out of range")
    row = session.scalar(
        select(LiftLog).where(
            LiftLog.user_id == user_id, LiftLog.date == day, LiftLog.exercise == target.key
        )
    )
    if row is None:
        row = LiftLog(user_id=user_id, date=day, exercise=target.key)
        session.add(row)
    row.weight, row.reps = float(weight), int(reps)
    session.flush()
    return row


def history(session: Session, user_id: int, key: str, before: date, limit: int = 2
            ) -> list[LiftLog]:
    """Earlier entries for an exercise, newest first."""
    return list(
        session.scalars(
            select(LiftLog)
            .where(LiftLog.user_id == user_id, LiftLog.exercise == key, LiftLog.date < before)
            .order_by(LiftLog.date.desc())
            .limit(limit)
        )
    )


def _weight(value: float, unit: str) -> str:
    return f"{value:g} {unit}"


def suggest(target: Target, past: list[LiftLog], day: date, options: dict) -> str:
    """One line on what to do today, from the last one or two sessions (newest first)."""
    unit = options["unit"]
    if not past:
        return "First time logging this: pick a weight you can do for every set."
    last = past[0]
    was = f"Last: {_weight(last.weight, unit)} x {last.reps}"
    gap = (day - last.date).days
    if gap > options["long_break_days"]:
        return f"{was}, {gap // 7} weeks ago. Start lighter and build back up."
    if target.high is None:
        return f"{was}. Same weight, beat {last.reps} reps."
    if last.reps >= target.high:
        up = _weight(last.weight + options["increase"], unit)
        return f"{was}. Go up to {up}, aim for {target.low}+ reps."
    if last.reps < target.low:
        twice = len(past) > 1 and past[1].weight == last.weight and past[1].reps < target.low
        if twice:
            return f"{was}. Under {target.low} reps twice: drop the weight about 10%."
        return f"{was}. Same weight, get to {target.low} reps."
    return f"{was}. Same weight, aim for {min(last.reps + 1, target.high)} reps."
