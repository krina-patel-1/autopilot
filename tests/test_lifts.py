import dataclasses
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autopilot import lifts
from autopilot.jobs import run_morning
from autopilot.main import create_app
from autopilot.workouts import load_program, workout_for

from conftest import active_workouts

REPO = Path(__file__).resolve().parent.parent
WORKOUTS = active_workouts()
MONDAY = date(2026, 12, 14)
OPTIONS = lifts.settings(None)
SQUAT = lifts.parse("Squat 4x6-10")


def test_parse_program_lines():
    assert SQUAT == lifts.Target("Squat", 4, 6, 10)
    assert lifts.parse("Lat pulldown 4x12") == lifts.Target("Lat pulldown", 4, 12, 12)
    assert lifts.parse("Side raises 3x8 + 8 pulses").name == "Side raises"
    amrap = lifts.parse("Leg curl 3xAMRAP (low weight, high reps)")
    assert (amrap.name, amrap.low) == ("Leg curl", None)
    assert lifts.parse("Single-arm rows 3x12 each").key == "single-arm rows"
    for line in ("Stretches", "50 crunches", "Cardio 30 min", "7s, 4 rounds", "30-min walk"):
        assert lifts.parse(line) is None
    program = load_program(WORKOUTS)
    loggable = [
        line for day in program["week"].values() for line in day["exercises"]
        if lifts.parse(line)
    ]
    assert len(loggable) == 17


def entry(days_ago, weight, reps):
    return lifts.LiftLog(date=MONDAY - timedelta(days=days_ago), weight=weight, reps=reps)


@pytest.mark.parametrize("past, expected", [
    ([], "First time logging this"),
    ([entry(7, 135, 8)], "Last: 135 lb x 8. Same weight, aim for 9 reps."),
    ([entry(7, 135, 10)], "Last: 135 lb x 10. Go up to 140 lb, aim for 6+ reps."),
    ([entry(7, 135, 5)], "Last: 135 lb x 5. Same weight, get to 6 reps."),
    ([entry(7, 135, 5), entry(14, 135, 4)], "Under 6 reps twice: drop the weight about 10%."),
    ([entry(7, 135, 5), entry(14, 130, 4)], "Same weight, get to 6 reps."),
    ([entry(42, 135, 10)], "Last: 135 lb x 10, 6 weeks ago. Start lighter and build back up."),
])
def test_progression(past, expected):
    assert expected in lifts.suggest(SQUAT, past, MONDAY, OPTIONS)


def test_amrap_and_custom_options():
    amrap = lifts.parse("Leg curl 3xAMRAP")
    assert "Same weight, beat 20 reps" in lifts.suggest(amrap, [entry(7, 40, 20)], MONDAY, OPTIONS)
    kg = lifts.settings({"progression": {"unit": "kg", "increase": 2.5}})
    assert "Go up to 62.5 kg" in lifts.suggest(SQUAT, [entry(7, 60, 10)], MONDAY, kg)


def test_log_on_the_page_then_next_week_suggests_more(sessions, user, settings, sender):
    full = dataclasses.replace(settings, workouts_path=str(WORKOUTS))
    run_morning(sessions, sender, full, today=MONDAY)
    app = TestClient(create_app(full, sessions, run_scheduler=False))
    page = app.get("/plan/tok123/2026-12-14").text
    assert page.count('class="lift"') == 5 and "First time logging this" in page  # not the warm-up
    url = "/plan/tok123/2026-12-14/lift"
    ok = app.post(url, data={"exercise": "Bench press 3x8-12", "weight": "135", "reps": "11"},
                  follow_redirects=False)
    assert ok.status_code == 303
    app.post(url, data={"exercise": "Bench press 3x8-12", "weight": "135", "reps": "12"})  # fix
    page = app.get("/plan/tok123/2026-12-14").text
    assert 'value="135"' in page and 'value="12"' in page and "Update" in page
    for bad in ({"exercise": "Bench 3x5", "weight": "1", "reps": "1"},       # not in the day
                {"exercise": "Warm-up", "weight": "1", "reps": "1"}):
        assert app.post(url, data=bad).status_code == 404
    assert app.post(url, data={"exercise": "Bench press 3x8-12", "weight": "x", "reps": "1"}
                    ).status_code == 400
    assert app.post(url, data={"exercise": "Bench press 3x8-12", "weight": "135", "reps": "0"}
                    ).status_code == 400
    assert app.post("/plan/wrong/2026-12-14/lift", data={}).status_code == 404
    with sessions() as s:
        assert len(lifts.history(s, user.id, "bench press", MONDAY + timedelta(days=1))) == 1
    next_monday = MONDAY + timedelta(days=7)
    run_morning(sessions, sender, full, today=next_monday)
    page = app.get(f"/plan/tok123/{next_monday}").text
    assert "Last: 135 lb x 12. Go up to 140 lb, aim for 8+ reps." in page


def test_paused_program_shows_the_note(tmp_path, sessions, user, settings, sender):
    text = (WORKOUTS).read_text().replace("paused: false", "paused: true")
    path = tmp_path / "workouts.yaml"
    path.write_text(text)
    summary = workout_for(load_program(path), MONDAY)["summary"]
    assert summary == "Paused (recovering)"
    paused = dataclasses.replace(settings, workouts_path=str(path))
    run_morning(sessions, sender, paused, today=MONDAY)
    assert "Workout: Paused (recovering)" in sender.sent[0][1]
    page = TestClient(create_app(paused, sessions, run_scheduler=False)).get(
        "/plan/tok123/2026-12-14").text
    assert "Paused (recovering)" in page and 'class="lift"' not in page
