from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from autopilot.challenges import resolve, set_item, status
from autopilot.config import ConfigError, load_config, sync
from autopilot.jobs import run_evening, run_morning
from autopilot.main import create_app
from autopilot.routines import add_routine, mark_done, tasks_for

START = date(2027, 1, 18)
CONFIG = """
user: {timezone: America/New_York, morning_time: "07:00", evening_time: "20:00"}
challenge: {preset: 75_hard, start_date: 2027-01-18}
"""


@pytest.fixture
def challenge(sessions, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG)
    with sessions() as s:
        user = sync(s, load_config(path), date(2026, 12, 10))
        s.commit()
        return status(s, user.id, START)


def complete(s, ch, day, skip=()):
    for item in ch.items:
        if item.key not in skip:
            set_item(s, ch.challenge_id, day, item.key, True)


def test_preset_has_the_seven_75_hard_items():
    resolved = resolve({"preset": "75_hard", "start_date": "2027-01-18"})
    assert resolved["name"] == "75 Hard" and resolved["days"] == 75
    assert len(resolved["items"]) == 7
    assert resolve({"preset": "75_hard", "enabled": False, "start_date": "2027-01-18"}) is None


def test_upcoming_before_the_start_date(sessions, challenge):
    with sessions() as s:
        before = status(s, 1, START - timedelta(days=1))
        assert before.state == "upcoming" and before.summary() is None


def test_day_count_grows_while_every_item_is_done(sessions, challenge):
    with sessions() as s:
        assert status(s, 1, START).day == 1
        complete(s, challenge, START)
        complete(s, challenge, START + timedelta(days=1))
        third = status(s, 1, START + timedelta(days=2))
        assert third.day == 3 and not third.reset
        assert third.summary() == "75 Hard: day 3"


def test_streak_resets_after_a_missed_item(sessions, challenge):
    """The spec's 'done when': the streak resets on a missed day."""
    with sessions() as s:
        complete(s, challenge, START)
        complete(s, challenge, START + timedelta(days=1), skip={"progress-photo"})
        third = status(s, 1, START + timedelta(days=2))
        assert third.day == 1 and third.reset
        assert third.summary() == "75 Hard: day 1 (streak reset)"
        complete(s, challenge, START + timedelta(days=2))
        assert status(s, 1, START + timedelta(days=3)).day == 2


def test_completes_after_75_full_days(sessions, challenge):
    with sessions() as s:
        for n in range(75):
            complete(s, challenge, START + timedelta(days=n))
        assert status(s, 1, START + timedelta(days=74)).day == 75
        assert status(s, 1, START + timedelta(days=75)).state == "complete"


def test_undo_reopens_an_item(sessions, challenge):
    with sessions() as s:
        set_item(s, challenge.challenge_id, START, "no-alcohol", True)
        set_item(s, challenge.challenge_id, START, "no-alcohol", False)
        assert len(status(s, 1, START).open_items) == 7
        with pytest.raises(LookupError):
            set_item(s, challenge.challenge_id, START, "nap", True)


def test_morning_message_shows_the_day(sessions, challenge, settings, sender):
    run_morning(sessions, sender, settings, today=START - timedelta(days=1))
    assert "75 Hard" not in sender.sent[0][1]
    run_morning(sessions, sender, settings, today=START)
    assert "75 Hard: day 1" in sender.sent[1][1]


def test_evening_lists_what_is_still_open(sessions, challenge, settings, sender):
    """The spec's 'done when': the evening text lists unfinished items."""
    with sessions() as s:
        add_routine(s, 1, "Clean room", {"type": "daily"}, START)
        add_routine(s, 1, "Read", {"type": "daily"}, START)
        s.commit()
    run_morning(sessions, sender, settings, today=START)
    with sessions() as s:
        read = next(t for t in tasks_for(s, 1, START) if t.title == "Read")
        mark_done(s, read.instance_id)
        complete(s, challenge, START, skip={"progress-photo", "no-alcohol"})
        s.commit()
    assert run_evening(sessions, sender, settings, today=START) is True
    body = sender.sent[1][1]
    assert "Still open: Clean room" in body and "Read" not in body
    assert "75 Hard day 1, still open: No alcohol, Progress photo" in body
    assert "Check off: https://example.test/plan/tok123/2027-01-18" in body
    assert run_evening(sessions, sender, settings, today=START) is False
    assert len(sender.sent) == 2


def test_evening_when_everything_is_done(sessions, user, settings, sender):
    assert run_evening(sessions, sender, settings, today=START) is True
    assert "Everything is checked off" in sender.sent[0][1]


def test_checklist_on_the_plan_page(sessions, challenge, settings, sender, monkeypatch):
    monkeypatch.setattr("autopilot.main.local_today", lambda user: START)
    run_morning(sessions, sender, settings, today=START)
    client = TestClient(create_app(settings, sessions, run_scheduler=False))
    page = "/plan/tok123/2027-01-18"
    assert "75 Hard: day 1 of 75" in client.get(page).text
    assert client.post(f"{page}/check/no-alcohol/done", follow_redirects=False).status_code == 303
    assert "1 of 7 done" in client.get(page).text
    client.post(f"{page}/check/no-alcohol/undo")
    assert "0 of 7 done" in client.get(page).text
    assert client.post(f"{page}/check/nap/done").status_code == 404
    assert client.post("/plan/wrong/2027-01-18/check/no-alcohol/done").status_code == 404
    # No checking off days that have not happened yet.
    assert client.post("/plan/tok123/2027-01-19/check/no-alcohol/done").status_code == 404


def test_switching_the_challenge_off(sessions, challenge, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG.replace("start_date", "enabled: false, start_date"))
    with sessions() as s:
        sync(s, load_config(path), date(2026, 12, 10))
        assert status(s, 1, START) is None


@pytest.mark.parametrize("bad", [
    CONFIG.replace("75_hard", "80_easy"),
    CONFIG.replace("2027-01-18", "soon"),
    CONFIG.replace(", start_date: 2027-01-18", ""),
])
def test_bad_challenge_config_rejected(tmp_path, bad):
    path = tmp_path / "config.yaml"
    path.write_text(bad)
    with pytest.raises(ConfigError, match="challenge"):
        load_config(path)


SOFT = CONFIG.replace("75_hard", "75_soft")


@pytest.fixture
def soft(sessions, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(SOFT + """routines:
  - {title: Read, repeat: {type: daily}, pause_during_challenge: true}
  - {title: Walk, repeat: {type: daily}}
""")
    with sessions() as s:
        user = sync(s, load_config(path), date(2026, 12, 10))
        s.commit()
        return status(s, user.id, START)


def test_75_soft_does_not_reset_on_a_missed_day(sessions, soft):
    assert [i.label for i in soft.items][3] == "Read 10 pages" and len(soft.items) == 4
    with sessions() as s:
        complete(s, soft, START)
        # day 2 is missed entirely
        complete(s, soft, START + timedelta(days=2))
        fourth = status(s, 1, START + timedelta(days=3))
        assert fourth.day == 4 and not fourth.reset and fourth.full_days == 2
        assert fourth.summary() == "75 Soft: day 4, 2 of 3 full days"
        assert status(s, 1, START + timedelta(days=74)).day == 75
        assert status(s, 1, START + timedelta(days=75)).state == "complete"


def test_overlapping_routines_pause_while_the_challenge_runs(sessions, soft):
    from autopilot.routines import materialize

    def titles(s, day):
        materialize(s, 1, day)
        return [t.title for t in tasks_for(s, 1, day)]

    with sessions() as s:
        assert titles(s, START - timedelta(days=1)) == ["Read", "Walk"]
        assert titles(s, START) == ["Walk"]                      # Read is on the checklist now
        assert titles(s, START + timedelta(days=74)) == ["Walk"]
        assert titles(s, START + timedelta(days=75)) == ["Read", "Walk"]  # challenge over
