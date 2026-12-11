import dataclasses
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autopilot import calendar_feed, jobs
from autopilot.calendar_feed import events_on, todays_events
from autopilot.jobs import run_morning
from autopilot.main import create_app
from autopilot.workouts import WorkoutError, load_program, workout_for

from conftest import active_workouts

REPO = Path(__file__).resolve().parent.parent
WORKOUTS = active_workouts()
MONDAY = date(2026, 12, 14)
TZ = "America/New_York"

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:1
DTSTART:20261214T190000Z
DTEND:20261214T200000Z
SUMMARY:Dentist
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART;VALUE=DATE:20261214
DTEND;VALUE=DATE:20261215
SUMMARY:Mom's birthday
END:VEVENT
BEGIN:VEVENT
UID:3
DTSTART;TZID=America/New_York:20261207T090000
DTEND;TZID=America/New_York:20261207T093000
RRULE:FREQ=WEEKLY
SUMMARY:Team sync
END:VEVENT
BEGIN:VEVENT
UID:4
DTSTART:20261215T030000Z
DTEND:20261215T040000Z
SUMMARY:Late call
END:VEVENT
BEGIN:VEVENT
UID:5
DTSTART:20261216T150000Z
DTEND:20261216T160000Z
SUMMARY:Wednesday thing
END:VEVENT
BEGIN:VEVENT
UID:6
DTSTART:20261214T170000Z
DTEND:20261214T180000Z
STATUS:CANCELLED
SUMMARY:Cancelled lunch
END:VEVENT
END:VCALENDAR
"""


def test_every_day_of_the_repo_program_loads():
    program = load_program(WORKOUTS)
    assert workout_for(program, date(2026, 12, 13)) is None  # Sunday: rest
    names = [workout_for(program, date(2026, 12, 14 + n))["name"] for n in range(6)]  # Mon..Sat
    assert names[0] == "Upper body A" and names[2] == "Cardio and core"
    monday = workout_for(program, MONDAY)
    assert "Bench press 3x8-12" in monday["exercises"]
    assert monday["summary"] == "Upper body A (6 exercises)"


def test_bad_program_is_rejected(tmp_path):
    bad = tmp_path / "w.yaml"
    bad.write_text("week:\n  funday:\n    name: X\n    exercises: [a]\n")
    with pytest.raises(WorkoutError, match="unknown weekday"):
        load_program(bad)
    bad.write_text("week:\n  mon:\n    name: X\n")
    with pytest.raises(WorkoutError, match="list of exercises"):
        load_program(bad)


def test_events_for_the_local_day_in_order():
    events = events_on(ICS, MONDAY, TZ)
    assert events == [
        {"time": "", "title": "Mom's birthday"},
        {"time": "9:00 AM", "title": "Team sync"},      # weekly repeat
        {"time": "2:00 PM", "title": "Dentist"},        # 19:00 UTC
        {"time": "10:00 PM", "title": "Late call"},     # Tuesday in UTC, Monday locally
    ]


def test_calendar_failure_never_blocks_and_never_logs_the_link(monkeypatch, caplog):
    assert todays_events("", MONDAY, TZ) is None
    with pytest.raises(ValueError):
        calendar_feed.fetch("file:///etc/passwd")

    def boom(url, timeout=10):
        raise OSError(f"cannot reach {url}")

    monkeypatch.setattr(calendar_feed, "fetch", boom)
    assert todays_events("https://example.test/secret-abc.ics", MONDAY, TZ) is None
    assert "secret-abc" not in caplog.text


def test_workout_and_calendar_in_the_message_and_on_the_page(
    sessions, user, settings, sender, monkeypatch
):
    monkeypatch.setattr(jobs, "todays_events", lambda url, day, tz: events_on(ICS, day, tz))
    full = dataclasses.replace(settings, workouts_path=str(WORKOUTS))
    run_morning(sessions, sender, full, today=MONDAY)
    message = sender.sent[0][1]
    assert "Calendar: Mom's birthday, 9:00 AM Team sync, 2:00 PM Dentist" in message
    assert "Workout: Upper body A (6 exercises)" in message
    page = TestClient(create_app(full, sessions, run_scheduler=False)).get(
        "/plan/tok123/2026-12-14").text
    assert "Workout: Upper body A" in page and "Barbell row 3x8-12" in page
    assert "Mom&#x27;s birthday" in page and "8,000+ steps daily" in page
