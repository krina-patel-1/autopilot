"""Fires the morning and evening jobs at the configured times in the user's timezone."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .delivery import Sender
from .jobs import run_evening, run_morning
from .models import User
from .settings import Settings

log = logging.getLogger(__name__)


def start_scheduler(
    sessions: sessionmaker[Session], sender: Sender, settings: Settings
) -> BackgroundScheduler | None:
    with sessions() as session:
        user = session.scalars(select(User).order_by(User.id)).first()
    if user is None:
        log.warning("no user yet; scheduler not started. Run `autopilot sync`.")
        return None

    tz = ZoneInfo(user.timezone)
    scheduler = BackgroundScheduler(timezone=tz)
    now = datetime.now(tz)

    def add(name: str, job: Callable[..., bool], at: str) -> None:
        hour, minute = (int(part) for part in at.split(":"))

        def run() -> None:
            try:
                job(sessions, sender, settings)
            except Exception:  # noqa: BLE001, S110 - the job logs and alerts by itself
                pass

        scheduler.add_job(
            run,
            CronTrigger(hour=hour, minute=minute, timezone=tz),
            id=name,
            misfire_grace_time=3600,
            coalesce=True,
        )
        # If the app restarted after the scheduled time, catch up. Each job sends
        # at most once a day, so this is safe when today's message already went out.
        if (now.hour, now.minute) >= (hour, minute):
            scheduler.add_job(run, id=f"{name}-catch-up")

    add("morning", run_morning, user.morning_time)
    add("evening", run_evening, user.evening_time)
    scheduler.start()
    return scheduler
