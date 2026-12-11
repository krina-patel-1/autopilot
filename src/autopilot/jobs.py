"""Scheduled jobs. The morning job builds, saves and sends today's plan exactly once."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from . import ai_meals, oura
from .calendar_feed import todays_events
from .challenges import status as challenge_status
from .delivery import Sender
from .meals import DietRules, MealError, build_day, load_meals, summarize
from .models import PENDING, DailyPlan, TaskInstance, User
from .plan import Plan, render_evening, render_message
from .routines import materialize, tasks_for
from .settings import Settings
from .workouts import WorkoutError, load_program, workout_for

log = logging.getLogger(__name__)

FALLBACK_TEXT = "Autopilot could not build today's plan. Check the app logs."


def local_today(user: User) -> date:
    return datetime.now(ZoneInfo(user.timezone)).date()


def plan_link(settings: Settings, day: date) -> str | None:
    if not settings.plan_token:
        return None
    return f"{settings.base_url}/plan/{settings.plan_token}/{day.isoformat()}"


def recent_meals(session: Session, user_id: int, today: date, days: int = 6) -> list[str]:
    """Names of the meals planned over the last few days, newest first."""
    rows = session.scalars(
        select(DailyPlan)
        .where(DailyPlan.user_id == user_id, DailyPlan.date < today)
        .order_by(DailyPlan.date.desc())
        .limit(days)
    )
    names: list[str] = []
    for row in rows:
        for item in (row.meals or {}).get("items", []):
            if item["name"] not in names:
                names.append(item["name"])
    return names


def plan_meals(settings: Settings, today: date, recent: list[str] | None = None) -> dict | None:
    """Today's validated meals, or None. A meal problem never blocks the rest of the plan.

    With an API key set, Claude arranges the day and the validator checks it; the
    built-in plan is used whenever that does not produce a valid day.
    """
    try:
        diet = (yaml.safe_load(Path(settings.config_path).read_text()) or {}).get("diet")
        library = load_meals(settings.meals_path)
        rules = DietRules.from_config(diet)
        plan, source = build_day(library, rules, today), "rules"
        if settings.anthropic_api_key:
            arranged = ai_meals.arrange(
                library, rules, today, plan, recent or [],
                settings.anthropic_api_key, settings.ai_model,
            )
            if arranged:
                plan, source = arranged, "claude"
        return {**summarize(plan), "source": source}
    except FileNotFoundError:
        return None
    except (MealError, yaml.YAMLError) as exc:
        log.error("no meal plan today: %s", exc)
        return None


def plan_workout(settings: Settings, today: date) -> dict | None:
    """Today's workout from the weekly program, or None. Never blocks the plan."""
    try:
        return workout_for(load_program(settings.workouts_path), today)
    except FileNotFoundError:
        return None
    except (WorkoutError, yaml.YAMLError) as exc:
        log.error("no workout today: %s", exc)
        return None


def build_plan(session: Session, user: User, today: date, settings: Settings) -> DailyPlan:
    """Create today's plan row if it does not exist yet, and return it."""
    row = session.scalar(
        select(DailyPlan).where(DailyPlan.user_id == user.id, DailyPlan.date == today)
    )
    if row is not None:
        return row
    materialize(session, user.id, today)
    plan = Plan(
        day=today,
        tasks=tasks_for(session, user.id, today),
        challenge=challenge_status(session, user.id, today),
        workout=plan_workout(settings, today),
        meals=plan_meals(settings, today, recent_meals(session, user.id, today)),
        health=oura.daily_summary(session, user.id, settings, today),
        events=todays_events(settings.calendar_ics_url, today, user.timezone),
    )
    row = DailyPlan(
        user_id=user.id,
        date=today,
        tasks=[task.as_dict() for task in plan.tasks],
        workout=plan.workout,
        meals=plan.meals,
        events=plan.events,
        health=plan.health,
        validated=plan.meals is not None,
        message=render_message(plan, plan_link(settings, today)),
    )
    session.add(row)
    session.flush()
    return row


def run_morning(
    sessions: sessionmaker[Session],
    sender: Sender,
    settings: Settings,
    today: date | None = None,
) -> bool:
    """Send today's plan. Returns True if a message went out, False if already sent.

    The plan row records sent_at, so a restart or a second trigger on the same day
    does not send twice. On any failure a short fallback message is sent instead.
    """
    try:
        with sessions() as session:
            user = session.scalars(select(User).order_by(User.id)).first()
            if user is None:
                raise RuntimeError("no user in the database; run `autopilot sync` first")
            today = today or local_today(user)
            row = build_plan(session, user, today, settings)
            session.commit()  # keep the plan even if sending fails
            if row.sent_at is not None:
                log.info("plan for %s already sent", today)
                return False
            sender.send(f"Autopilot plan, {today.strftime('%a %b')} {today.day}", row.message)
            row.sent_at = datetime.now(UTC)
            session.commit()
            return True
    except Exception:
        log.exception("morning job failed")
        try:
            sender.send("Autopilot problem", FALLBACK_TEXT)
        except Exception:
            log.exception("fallback message failed too")
        raise


def run_evening(
    sessions: sessionmaker[Session],
    sender: Sender,
    settings: Settings,
    today: date | None = None,
) -> bool:
    """Send the evening check-in listing what is still open. At most once per day."""
    try:
        with sessions() as session:
            user = session.scalars(select(User).order_by(User.id)).first()
            if user is None:
                raise RuntimeError("no user in the database; run `autopilot sync` first")
            today = today or local_today(user)
            row = build_plan(session, user, today, settings)
            session.commit()
            if row.evening_sent_at is not None:
                log.info("evening check-in for %s already sent", today)
                return False
            ids = [task["instance_id"] for task in row.tasks]
            still_pending = set(
                session.scalars(
                    select(TaskInstance.id).where(
                        TaskInstance.id.in_(ids), TaskInstance.status == PENDING
                    )
                )
            )
            open_tasks = [t["title"] for t in row.tasks if t["instance_id"] in still_pending]
            message = render_evening(
                open_tasks, challenge_status(session, user.id, today), plan_link(settings, today)
            )
            sender.send(f"Autopilot check-in, {today.strftime('%a %b')} {today.day}", message)
            row.evening_sent_at = datetime.now(UTC)
            session.commit()
            return True
    except Exception:
        log.exception("evening job failed")
        raise
