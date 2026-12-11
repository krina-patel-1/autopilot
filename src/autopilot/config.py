"""Load config.yaml and sync it into the database."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from .challenges import resolve
from .models import Challenge, DailyPlan, Routine, User
from .recurrence import validate_rule

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ConfigError(ValueError):
    pass


def load_config(path: str | Path) -> dict:
    with open(path) as f:
        config = yaml.safe_load(f) or {}
    user = config.get("user") or {}
    try:
        ZoneInfo(str(user.get("timezone")))
    except (KeyError, ValueError, OSError):
        raise ConfigError(f"unknown user.timezone: {user.get('timezone')!r}") from None
    for key in ("morning_time", "evening_time"):
        if not _TIME.match(str(user.get(key, ""))):
            raise ConfigError(f"user.{key} must look like \"07:00\", got {user.get(key)!r}")
    titles = set()
    for item in config.get("routines") or []:
        title = str(item.get("title", "")).strip()
        if not title:
            raise ConfigError("every routine needs a title")
        if title.lower() in titles:
            raise ConfigError(f"routine listed twice: {title!r}")
        titles.add(title.lower())
        when = item.get("time")
        if when is not None and not _TIME.match(str(when)):
            raise ConfigError(f"routine {title!r}: time must look like \"07:30\", got {when!r}")
        try:
            item["repeat"] = validate_rule(item.get("repeat"))
        except ValueError as exc:
            raise ConfigError(f"routine {title!r}: {exc}") from None
    try:
        config["challenge"] = resolve(config.get("challenge"))
    except ValueError as exc:
        raise ConfigError(f"challenge: {exc}") from None
    return config


def sync(session: Session, config: dict, today: date, email: str | None = None) -> User:
    """Make the database match config.yaml.

    Creates the single user, adds new routines, updates changed repeat rules and
    deactivates routines removed from the file. History is never deleted.
    """
    settings = config["user"]
    user = session.scalars(select(User).order_by(User.id)).first()
    if user is None:
        user = User()
        session.add(user)
    user.timezone = settings["timezone"]
    user.morning_time = settings["morning_time"]
    user.evening_time = settings["evening_time"]
    if email:
        user.email = email
    session.flush()

    # A task added after today's plan went out starts tomorrow, so it never
    # shows up as overdue for a day it was not on the plan.
    planned_today = session.scalar(
        select(DailyPlan.id).where(DailyPlan.user_id == user.id, DailyPlan.date == today)
    )
    first_day = today + timedelta(days=1) if planned_today else today

    existing = {
        r.title.lower(): r
        for r in session.scalars(select(Routine).where(Routine.user_id == user.id))
    }
    wanted = {str(item["title"]).strip().lower(): item for item in config.get("routines") or []}
    for key, item in wanted.items():
        routine = existing.get(key)
        if routine is None:
            session.add(
                Routine(
                    user_id=user.id,
                    title=str(item["title"]).strip(),
                    repeat_rule=item["repeat"],
                    start_date=first_day,
                    time=item.get("time"),
                    pause_during_challenge=bool(item.get("pause_during_challenge", False)),
                )
            )
        else:
            routine.repeat_rule = item["repeat"]
            routine.time = item.get("time")
            routine.pause_during_challenge = bool(item.get("pause_during_challenge", False))
            routine.active = True
    for key, routine in existing.items():
        if key not in wanted:
            routine.active = False
    session.flush()

    wanted_challenge = config.get("challenge")
    challenges = {
        c.name: c for c in session.scalars(select(Challenge).where(Challenge.user_id == user.id))
    }
    for challenge in challenges.values():
        challenge.active = False
    if wanted_challenge:
        challenge = challenges.get(wanted_challenge["name"])
        if challenge is None:
            challenge = Challenge(user_id=user.id, name=wanted_challenge["name"])
            session.add(challenge)
        challenge.items = wanted_challenge["items"]
        challenge.days = wanted_challenge["days"]
        challenge.start_date = wanted_challenge["start_date"]
        challenge.reset_on_miss = wanted_challenge["reset_on_miss"]
        challenge.active = True
    session.flush()
    return user
