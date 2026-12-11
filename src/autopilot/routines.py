"""Routines engine: turn repeat rules into dated task instances and roll missed ones forward.

Rollover rule: a task that was not done stays on the plan, marked overdue, until it is
done, skipped, or its routine comes due again. When it comes due again the old occurrence
is closed as "missed" and the new one takes its place, so a routine never appears twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .challenges import is_running
from .models import DONE, MISSED, PENDING, SKIPPED, Routine, TaskInstance
from .recurrence import due_dates, validate_rule

# How far back to create occurrences if the job has not run for a long time.
MAX_CATCH_UP_DAYS = 400


@dataclass(frozen=True)
class DueTask:
    instance_id: int
    title: str
    due_date: date
    days_overdue: int
    time: str | None = None  # "HH:MM", or None for an all-day task

    @property
    def overdue(self) -> bool:
        return self.days_overdue > 0

    def label(self) -> str:
        name = f"{self.title} {self.time}" if self.time else self.title
        if not self.overdue:
            return name
        if self.days_overdue == 1:
            return f"{name} (overdue 1 day)"
        return f"{name} (overdue {self.days_overdue} days)"

    def as_dict(self) -> dict:
        return {
            "instance_id": self.instance_id,
            "title": self.title,
            "due_date": self.due_date.isoformat(),
            "days_overdue": self.days_overdue,
            "time": self.time,
        }


def add_routine(
    session: Session,
    user_id: int,
    title: str,
    repeat_rule: dict,
    start_date: date,
    time: str | None = None,
) -> Routine:
    routine = Routine(
        user_id=user_id,
        title=title.strip(),
        repeat_rule=validate_rule(repeat_rule),
        start_date=start_date,
        time=time,
    )
    session.add(routine)
    session.flush()
    return routine


def materialize(session: Session, user_id: int, today: date) -> None:
    """Create any occurrences due up to today, and close ones a newer occurrence replaced.

    Safe to run any number of times a day.
    """
    routines = session.scalars(
        select(Routine).where(Routine.user_id == user_id, Routine.active)
    ).all()
    for routine in routines:
        last = session.scalar(
            select(func.max(TaskInstance.due_date)).where(TaskInstance.routine_id == routine.id)
        )
        start = last + timedelta(days=1) if last else routine.start_date
        start = max(start, today - timedelta(days=MAX_CATCH_UP_DAYS))
        for due in due_dates(routine.repeat_rule, start, today):
            if routine.pause_during_challenge and is_running(session, user_id, due):
                continue
            session.add(TaskInstance(user_id=user_id, routine_id=routine.id, due_date=due))
        session.flush()

        pending = session.scalars(
            select(TaskInstance)
            .where(TaskInstance.routine_id == routine.id, TaskInstance.status == PENDING)
            .order_by(TaskInstance.due_date)
        ).all()
        # While paused for a challenge, nothing from this routine stays on the plan.
        paused = routine.pause_during_challenge and is_running(session, user_id, today)
        for stale in pending if paused else pending[:-1]:
            stale.status = MISSED
    session.flush()


def tasks_for(session: Session, user_id: int, today: date) -> list[DueTask]:
    """Open tasks for today: overdue first (oldest first), then those due today.

    Tasks due today are ordered by time of day, with all-day tasks last.
    """
    rows = session.execute(
        select(TaskInstance, Routine.title, Routine.time)
        .join(Routine, TaskInstance.routine_id == Routine.id)
        .where(
            TaskInstance.user_id == user_id,
            TaskInstance.status == PENDING,
            TaskInstance.due_date <= today,
            Routine.active,
        )
    ).all()
    tasks = [
        DueTask(inst.id, title, inst.due_date, (today - inst.due_date).days, time)
        for inst, title, time in rows
    ]
    return sorted(tasks, key=lambda t: (t.due_date, t.time or "99:99", t.title.lower()))


def _close(session: Session, instance_id: int, status: str) -> TaskInstance:
    instance = session.get(TaskInstance, instance_id)
    if instance is None:
        raise LookupError(f"no task instance {instance_id}")
    instance.status = status
    instance.completed_at = datetime.now(UTC) if status == DONE else None
    session.flush()
    return instance


def reopen(session: Session, instance_id: int) -> TaskInstance:
    """Undo a done or skip."""
    return _close(session, instance_id, PENDING)


def mark_done(session: Session, instance_id: int) -> TaskInstance:
    return _close(session, instance_id, DONE)


def mark_skipped(session: Session, instance_id: int) -> TaskInstance:
    return _close(session, instance_id, SKIPPED)
