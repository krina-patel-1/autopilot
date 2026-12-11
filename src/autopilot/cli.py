"""Command line: autopilot sync | morning | tasks | done | skip"""

from __future__ import annotations

import argparse
import logging
import sys

from sqlalchemy import select

from .config import load_config, sync
from .db import make_session_factory
from .delivery import make_sender
from .jobs import local_today, run_evening, run_morning
from .models import User
from .routines import mark_done, mark_skipped, materialize, tasks_for
from .settings import load_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="autopilot")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sync", help="load config.yaml into the database")
    sub.add_parser("morning", help="build and send today's plan now (once per day)")
    sub.add_parser("evening", help="send the evening check-in now (once per day)")
    sub.add_parser("tasks", help="list today's open tasks")
    for name in ("done", "skip"):
        p = sub.add_parser(name, help=f"mark a task {name} by the number shown in `tasks`")
        p.add_argument("id", type=int)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO)
    settings = load_settings()
    sessions = make_session_factory(settings.database_url)

    if args.command == "morning":
        sent = run_morning(sessions, make_sender(settings), settings)
        print("sent" if sent else "already sent today")
        return 0

    if args.command == "evening":
        sent = run_evening(sessions, make_sender(settings), settings)
        print("sent" if sent else "already sent today")
        return 0

    with sessions() as session:
        if args.command == "sync":
            config = load_config(settings.config_path)
            user = session.scalars(select(User).order_by(User.id)).first()
            # A new routine starts today in the user's timezone.
            tz_user = user or User(timezone=config["user"]["timezone"])
            tz_user.timezone = config["user"]["timezone"]
            sync(session, config, local_today(tz_user), email=settings.email_to or None)
            session.commit()
            print(f"synced {len(config.get('routines') or [])} routine(s)")
            return 0

        user = session.scalars(select(User).order_by(User.id)).first()
        if user is None:
            print("no user yet; run `autopilot sync` first", file=sys.stderr)
            return 1
        today = local_today(user)
        if args.command == "tasks":
            materialize(session, user.id, today)
            session.commit()
            tasks = tasks_for(session, user.id, today)
            for task in tasks:
                print(f"{task.instance_id:>4}  {task.label()}")
            if not tasks:
                print("nothing due")
        else:
            try:
                (mark_done if args.command == "done" else mark_skipped)(session, args.id)
            except LookupError as exc:
                print(exc, file=sys.stderr)
                return 1
            session.commit()
            print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
