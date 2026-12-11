from datetime import date, timedelta

from sqlalchemy import select

from autopilot.models import DONE, MISSED, SKIPPED, TaskInstance
from autopilot.routines import add_routine, mark_done, mark_skipped, materialize, tasks_for

from conftest import FRI, SAT

WEEKLY_FRI = {"type": "weekly", "weekday": "fri"}


def today_tasks(s, user, day):
    materialize(s, user.id, day)
    return tasks_for(s, user.id, day)


def test_friday_task_appears_friday_then_overdue_saturday(sessions, user):
    """The spec's 'done when' for the routines engine."""
    with sessions() as s:
        add_routine(s, user.id, "Clean room", WEEKLY_FRI, start_date=date(2026, 12, 7))
        assert today_tasks(s, user, date(2026, 12, 10)) == []

        (fri,) = today_tasks(s, user, FRI)
        assert fri.label() == "Clean room"

        (sat,) = today_tasks(s, user, SAT)
        assert sat.overdue and sat.label() == "Clean room (overdue 1 day)"
        assert sat.instance_id == fri.instance_id


def test_done_task_does_not_roll_forward(sessions, user):
    with sessions() as s:
        add_routine(s, user.id, "Clean room", WEEKLY_FRI, start_date=FRI)
        (task,) = today_tasks(s, user, FRI)
        inst = mark_done(s, task.instance_id)
        assert inst.status == DONE and inst.completed_at is not None
        assert today_tasks(s, user, SAT) == []


def test_skipped_task_does_not_roll_forward_and_returns_next_week(sessions, user):
    with sessions() as s:
        add_routine(s, user.id, "Clean room", WEEKLY_FRI, start_date=FRI)
        (task,) = today_tasks(s, user, FRI)
        assert mark_skipped(s, task.instance_id).status == SKIPPED
        assert today_tasks(s, user, SAT) == []
        (again,) = today_tasks(s, user, FRI + timedelta(days=7))
        assert not again.overdue


def test_materialize_is_idempotent(sessions, user):
    with sessions() as s:
        add_routine(s, user.id, "Clean room", WEEKLY_FRI, start_date=FRI)
        for _ in range(3):
            materialize(s, user.id, FRI)
        assert len(s.scalars(select(TaskInstance)).all()) == 1


def test_new_occurrence_replaces_missed_one(sessions, user):
    """A daily task missed twice shows once, due today, not three times."""
    with sessions() as s:
        add_routine(s, user.id, "Vitamins", {"type": "daily"}, start_date=FRI)
        today_tasks(s, user, FRI)
        today_tasks(s, user, SAT)
        (task,) = today_tasks(s, user, SAT + timedelta(days=1))
        assert not task.overdue
        statuses = [i.status for i in s.scalars(
            select(TaskInstance).order_by(TaskInstance.due_date))]
        assert statuses == [MISSED, MISSED, "pending"]


def test_catches_up_after_days_without_running(sessions, user):
    with sessions() as s:
        add_routine(s, user.id, "Clean room", WEEKLY_FRI, start_date=FRI)
        # First run is three weeks late, on a Wednesday.
        (task,) = today_tasks(s, user, date(2026, 12, 30))
        assert task.due_date == date(2026, 12, 25) and task.days_overdue == 5
        assert len(s.scalars(select(TaskInstance)).all()) == 3


def test_overdue_listed_before_due_today(sessions, user):
    with sessions() as s:
        add_routine(s, user.id, "Clean room", WEEKLY_FRI, start_date=FRI)
        add_routine(s, user.id, "Laundry", {"type": "weekly", "weekday": "sat"}, start_date=FRI)
        today_tasks(s, user, FRI)
        assert [t.title for t in today_tasks(s, user, SAT)] == ["Clean room", "Laundry"]


def test_inactive_routine_is_hidden(sessions, user):
    with sessions() as s:
        routine = add_routine(s, user.id, "Clean room", WEEKLY_FRI, start_date=FRI)
        today_tasks(s, user, FRI)
        routine.active = False
        assert today_tasks(s, user, SAT) == []


def test_timed_tasks_come_first_in_time_order(sessions, user):
    with sessions() as s:
        add_routine(s, user.id, "Read", {"type": "daily"}, FRI)
        add_routine(s, user.id, "Workout", {"type": "daily"}, FRI, time="17:30")
        add_routine(s, user.id, "Walk", {"type": "daily"}, FRI, time="07:00")
        tasks = today_tasks(s, user, FRI)
        assert [t.label() for t in tasks] == ["Walk 07:00", "Workout 17:30", "Read"]


def test_upgrade_adds_new_columns_to_an_old_database():
    from sqlalchemy import create_engine, inspect, text

    from autopilot.db import upgrade

    engine = create_engine("sqlite://")
    with engine.begin() as conn:  # the routines table as first deployed, without `time`
        conn.execute(text(
            "CREATE TABLE routines (id INTEGER PRIMARY KEY, user_id INTEGER, title VARCHAR(200),"
            " repeat_rule JSON, start_date DATE, active BOOLEAN)"))
        conn.execute(text(
            "INSERT INTO routines VALUES (1, 1, 'Clean room', '{}', '2026-12-10', 1)"))
    upgrade(engine)
    upgrade(engine)  # safe to repeat
    assert "time" in {c["name"] for c in inspect(engine).get_columns("routines")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title, time FROM routines")).one() == ("Clean room", None)
