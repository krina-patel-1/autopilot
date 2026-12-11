"""Challenge mode: a daily checklist with a streak, such as 75 Hard.

The day count is worked out from the check-off log, not stored: missing any item
on a day sends the count back to day 1 the next morning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Challenge, ChallengeLog

PRESETS: dict[str, dict] = {
    "75_hard": {
        "name": "75 Hard",
        "days": 75,
        "items": [
            "Workout 1 (45 min)",
            "Workout 2 (45 min, outdoors)",
            "Follow the diet",
            "No alcohol",
            "Drink a gallon of water",
            "Read 10 pages of nonfiction",
            "Progress photo",
        ],
        "reset_on_miss": True,
    },
    # A gentler version: one session a day, and a missed day does not restart the count.
    "75_soft": {
        "name": "75 Soft",
        "days": 75,
        "items": [
            "Move 45 min (workout or walk; rest day: 30-min walk)",
            "Eat well, follow the diet",
            "Drink 3 x 40 oz water",
            "Read 10 pages",
        ],
        "reset_on_miss": False,
    },
}


def item_key(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def resolve(config: dict | None) -> dict | None:
    """Turn the `challenge` section of config.yaml into name, days, items and start date.

    Returns None when there is no challenge or it is switched off.
    Raises ValueError with a readable message when the section is wrong.
    """
    if not config or not config.get("enabled", True):
        return None
    preset = PRESETS.get(str(config.get("preset", "")), {})
    if config.get("preset") and not preset:
        raise ValueError(f"unknown preset {config['preset']!r}; known: {sorted(PRESETS)}")
    labels = config.get("items") or preset.get("items")
    if not labels:
        raise ValueError("needs a preset or a list of items")
    labels = [str(label).strip() for label in labels]
    keys = [item_key(label) for label in labels]
    if "" in keys or len(set(keys)) != len(keys):
        raise ValueError("items must be non-empty and different from each other")
    start = config.get("start_date")
    if not isinstance(start, date):
        try:
            start = date.fromisoformat(str(start))
        except ValueError:
            raise ValueError(
                f"start_date must be a date like 2027-01-18, got {start!r}"
            ) from None
    days = config.get("days", preset.get("days"))
    if not isinstance(days, int) or days < 1:
        raise ValueError(f"days must be a whole number of at least 1, got {days!r}")
    return {
        "name": str(config.get("name") or preset.get("name") or "Challenge"),
        "days": days,
        "items": [{"key": key, "label": label} for key, label in zip(keys, labels, strict=True)],
        "start_date": start,
        "reset_on_miss": bool(config.get("reset_on_miss", preset.get("reset_on_miss", True))),
    }


@dataclass(frozen=True)
class Item:
    key: str
    label: str
    done: bool


@dataclass(frozen=True)
class ChallengeDay:
    challenge_id: int
    name: str
    state: str          # "upcoming", "active" or "complete"
    day: int            # day number within the current run; 0 unless active
    total_days: int
    start_date: date
    reset: bool         # True on the first day after a missed day
    items: list[Item]
    full_days: int = 0  # days before this one with every item done
    reset_on_miss: bool = True

    @property
    def open_items(self) -> list[Item]:
        return [item for item in self.items if not item.done]

    def summary(self) -> str | None:
        """One line for the morning message, or None when there is nothing to say."""
        if self.state == "active" and not self.reset_on_miss:
            if self.day == 1:
                return f"{self.name}: day 1"
            return f"{self.name}: day {self.day}, {self.full_days} of {self.day - 1} full days"
        if self.state == "active":
            note = " (streak reset)" if self.reset else ""
            return f"{self.name}: day {self.day}{note}"
        if self.state == "complete":
            return f"{self.name}: complete"
        return None


def status(session: Session, user_id: int, on: date) -> ChallengeDay | None:
    challenge = session.scalars(
        select(Challenge)
        .where(Challenge.user_id == user_id, Challenge.active)
        .order_by(Challenge.id)
    ).first()
    if challenge is None:
        return None

    keys = {item["key"] for item in challenge.items}
    done_by_day: dict[date, set[str]] = {}
    for log in session.scalars(
        select(ChallengeLog).where(
            ChallengeLog.challenge_id == challenge.id,
            ChallengeLog.date >= challenge.start_date,
            ChallengeLog.date <= on,
            ChallengeLog.done,
        )
    ):
        done_by_day.setdefault(log.date, set()).add(log.item)

    def make(
        state: str, day: int, reset: bool, checked: set[str], full_days: int = 0
    ) -> ChallengeDay:
        return ChallengeDay(
            challenge_id=challenge.id,
            name=challenge.name,
            state=state,
            day=day,
            total_days=challenge.days,
            start_date=challenge.start_date,
            reset=reset,
            items=[Item(i["key"], i["label"], i["key"] in checked) for i in challenge.items],
            full_days=full_days,
            reset_on_miss=challenge.reset_on_miss,
        )

    if on < challenge.start_date:
        return make("upcoming", 0, False, set())

    if not challenge.reset_on_miss:
        day_number = (on - challenge.start_date).days + 1
        if day_number > challenge.days:
            return make("complete", 0, False, keys)
        full = sum(1 for d, checked in done_by_day.items() if d < on and keys <= checked)
        return make("active", day_number, False, done_by_day.get(on, set()), full)

    # Walk the days before `on`: any incomplete day restarts the run the next day.
    run_start = challenge.start_date
    day = challenge.start_date
    while day < on:
        if keys <= done_by_day.get(day, set()):
            if (day - run_start).days + 1 >= challenge.days:
                return make("complete", 0, False, keys)
        else:
            run_start = day + timedelta(days=1)
        day += timedelta(days=1)

    reset = run_start == on and on > challenge.start_date
    return make("active", (on - run_start).days + 1, reset, done_by_day.get(on, set()))


def set_item(session: Session, challenge_id: int, on: date, key: str, done: bool) -> None:
    challenge = session.get(Challenge, challenge_id)
    if challenge is None or key not in {item["key"] for item in challenge.items}:
        raise LookupError(f"no checklist item {key!r}")
    log = session.scalar(
        select(ChallengeLog).where(
            ChallengeLog.challenge_id == challenge_id,
            ChallengeLog.date == on,
            ChallengeLog.item == key,
        )
    )
    if log is None:
        log = ChallengeLog(
            user_id=challenge.user_id, challenge_id=challenge_id, date=on, item=key
        )
        session.add(log)
    log.done = done
    session.flush()


def is_running(session: Session, user_id: int, on: date) -> bool:
    current = status(session, user_id, on)
    return current is not None and current.state == "active"
