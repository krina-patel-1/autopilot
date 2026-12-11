"""Build the daily plan and write the short morning message."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import oura
from .calendar_feed import label as event_label
from .challenges import ChallengeDay
from .routines import DueTask


@dataclass
class Plan:
    day: date
    tasks: list[DueTask] = field(default_factory=list)
    workout: dict | None = None
    meals: dict | None = None
    events: list[dict] | None = None  # None: no calendar connected or unreadable
    health: dict | None = None        # Oura scores, when connected and synced
    challenge: ChallengeDay | None = None


def render_message(plan: Plan, link: str | None) -> str:
    lines = [f"Good morning. {plan.day.strftime('%a')} plan:"]
    overdue = [task for task in plan.tasks if task.overdue]
    today = [task for task in plan.tasks if not task.overdue]
    if overdue:
        lines.append("Overdue: " + ", ".join(task.label() for task in overdue))
    if today:
        lines.append("Today: " + ", ".join(task.label() for task in today))
    if not plan.tasks:
        lines.append("Tasks: nothing due")
    if plan.health:
        lines.append("Oura: " + oura.describe(plan.health))
    if plan.events:
        lines.append("Calendar: " + ", ".join(event_label(event) for event in plan.events))
    if plan.workout:
        lines.append(f"Workout: {plan.workout['summary']}")
    if plan.meals:
        lines.append(f"Meals: {plan.meals['summary']}")
    summary = plan.challenge.summary() if plan.challenge else None
    if summary:
        lines.append(summary)
    if link:
        lines.append(f"Full plan: {link}")
    return "\n".join(lines)


def render_evening(
    open_tasks: list[str], challenge: ChallengeDay | None, link: str | None
) -> str:
    """The evening check-in: what is still open today."""
    open_items = challenge.open_items if challenge and challenge.state == "active" else []
    lines = ["Evening check-in."]
    if not open_tasks and not open_items:
        lines.append("Everything is checked off today. Nice work.")
    if open_tasks:
        lines.append("Still open: " + ", ".join(open_tasks))
    if open_items:
        lines.append(
            f"{challenge.name} day {challenge.day}, still open: "
            + ", ".join(item.label for item in open_items)
        )
    if link and (open_tasks or open_items):
        lines.append(f"Check off: {link}")
    return "\n".join(lines)
