from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from autopilot.config import ConfigError, load_config, sync
from autopilot.jobs import FALLBACK_TEXT, run_morning
from autopilot.main import create_app
from autopilot.models import DailyPlan, Routine
from autopilot.routines import add_routine

from conftest import FRI, SAT, FakeSender


def seed(sessions, user):
    with sessions() as s:
        add_routine(s, user.id, "Clean room", {"type": "weekly", "weekday": "fri"}, FRI)
        s.commit()


def test_morning_message_content(sessions, user, settings, sender):
    seed(sessions, user)
    assert run_morning(sessions, sender, settings, today=FRI) is True
    subject, body = sender.sent[0]
    assert body == (
        "Good morning. Fri plan:\n"
        "Today: Clean room\n"
        "Full plan: https://example.test/plan/tok123/2026-12-11"
    )


def test_sends_once_per_day_even_if_triggered_again(sessions, user, settings, sender):
    seed(sessions, user)
    assert run_morning(sessions, sender, settings, today=FRI) is True
    assert run_morning(sessions, sender, settings, today=FRI) is False
    assert len(sender.sent) == 1
    assert run_morning(sessions, sender, settings, today=SAT) is True
    assert "Clean room (overdue 1 day)" in sender.sent[1][1]


def test_empty_day(sessions, user, settings, sender):
    run_morning(sessions, sender, settings, today=FRI)
    assert "Tasks: nothing due" in sender.sent[0][1]


def test_failed_send_alerts_and_can_be_retried(sessions, user, settings):
    seed(sessions, user)
    sender = FakeSender(fail_first=True)
    with pytest.raises(ConnectionError):
        run_morning(sessions, sender, settings, today=FRI)
    assert sender.sent == [("Autopilot problem", FALLBACK_TEXT)]
    with sessions() as s:
        assert s.scalar(select(DailyPlan)).sent_at is None
    assert run_morning(sessions, sender, settings, today=FRI) is True


def test_plan_page_needs_the_token(sessions, user, settings, sender):
    seed(sessions, user)
    run_morning(sessions, sender, settings, today=FRI)
    client = TestClient(create_app(settings, sessions, run_scheduler=False))
    assert client.get("/health").json() == {"ok": True}
    page = client.get("/plan/tok123/2026-12-11")
    assert page.status_code == 200 and "Clean room" in page.text
    assert client.get("/plan/wrong/2026-12-11").status_code == 404
    assert client.get("/plan/tok123/2026-12-20").status_code == 404


def test_plan_page_closed_when_no_token_set(sessions, user, settings, sender):
    import dataclasses
    seed(sessions, user)
    run_morning(sessions, sender, settings, today=FRI)
    closed = dataclasses.replace(settings, plan_token="")
    client = TestClient(create_app(closed, sessions, run_scheduler=False))
    assert client.get("/plan//2026-12-11").status_code == 404
    assert client.get("/plan/tok123/2026-12-11").status_code == 404


def test_plan_page_escapes_titles(sessions, user, settings, sender):
    with sessions() as s:
        add_routine(s, user.id, "<script>x</script>", {"type": "daily"}, FRI)
        s.commit()
    run_morning(sessions, sender, settings, today=FRI)
    client = TestClient(create_app(settings, sessions, run_scheduler=False))
    assert "<script>x" not in client.get("/plan/tok123/2026-12-11").text


CONFIG = """
user: {timezone: America/Chicago, morning_time: "06:30", evening_time: "21:00"}
routines:
  - title: Clean room
    repeat: {type: weekly, weekday: fri}
  - title: Pay card
    repeat: {type: monthly, day: 1}
"""


def test_config_sync_adds_updates_and_deactivates(sessions, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG)
    with sessions() as s:
        user = sync(s, load_config(path), date(2026, 12, 10))
        assert (user.timezone, user.morning_time) == ("America/Chicago", "06:30")
        assert len(s.scalars(select(Routine)).all()) == 2

        path.write_text(CONFIG.replace("day: 1}", "day: 15}").replace(
            "  - title: Clean room\n    repeat: {type: weekly, weekday: fri}\n", ""))
        sync(s, load_config(path), date(2026, 12, 10))
        routines = {r.title: r for r in s.scalars(select(Routine))}
        assert len(routines) == 2
        assert routines["Clean room"].active is False
        assert routines["Pay card"].repeat_rule["day"] == 15


@pytest.mark.parametrize("bad", [
    CONFIG.replace("America/Chicago", "Mars/Olympus"),
    CONFIG.replace('"06:30"', '"7am"'),
    CONFIG.replace("weekday: fri", "weekday: someday"),
    CONFIG.replace("Pay card", "clean room"),
])
def test_bad_config_rejected(tmp_path, bad):
    path = tmp_path / "config.yaml"
    path.write_text(bad)
    with pytest.raises(ConfigError):
        load_config(path)


def test_repo_config_is_valid():
    from pathlib import Path
    load_config(Path(__file__).parent.parent / "config.yaml")


def test_test_message_endpoint(sessions, user, settings, sender):
    client = TestClient(create_app(settings, sessions, sender=sender, run_scheduler=False))
    assert client.get("/test-message/wrong").status_code == 404
    assert sender.sent == []
    assert client.get("/test-message/tok123").json() == {"sent": True, "delivery": "console"}
    assert sender.sent[0][0] == "Autopilot test"


def test_test_message_reports_failure(sessions, user, settings):
    sender = FakeSender(fail_first=True)
    client = TestClient(create_app(settings, sessions, sender=sender, run_scheduler=False))
    response = client.get("/test-message/tok123")
    assert response.status_code == 502 and "smtp down" in response.json()["detail"]


def test_task_added_after_todays_plan_starts_tomorrow(sessions, user, settings, sender, tmp_path):
    run_morning(sessions, sender, settings, today=FRI)
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG + "  - title: Read\n    repeat: {type: daily}\n")
    with sessions() as s:
        sync(s, load_config(path), FRI)
        s.commit()
    run_morning(sessions, sender, settings, today=SAT)
    assert "Read" in sender.sent[1][1] and "overdue" not in sender.sent[1][1]


def test_legal_pages_are_public_and_meet_registration_rules(sessions, settings):
    import dataclasses
    branded = dataclasses.replace(settings, brand_name="Jo <Example>", contact_email="a@b.test")
    client = TestClient(create_app(branded, sessions, run_scheduler=False))
    privacy = client.get("/privacy").text
    assert "<h1>Privacy Policy</h1>" in privacy and "Jo &lt;Example&gt;" in privacy
    assert ("We do not sell or share your SMS opt-in data or personal information "
            "with third parties for marketing purposes") in privacy
    terms = client.get("/terms").text
    assert "<h1>Terms &amp; Conditions</h1>" in terms and "SMS Terms" in terms
    assert "message and data rates may apply" in terms and "Jo &lt;Example&gt;" in terms
    assert "a@b.test" in terms


def test_mark_done_skip_and_undo_from_the_plan_page(sessions, user, settings, sender):
    seed(sessions, user)
    run_morning(sessions, sender, settings, today=FRI)
    client = TestClient(create_app(settings, sessions, run_scheduler=False))
    page = "/plan/tok123/2026-12-11"
    assert "0 of 1 done" in client.get(page).text

    done = client.post(f"{page}/task/1/done", follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == page
    text = client.get(page).text
    assert "1 of 1 done" in text and "Undo" in text

    # A task done on Friday is not overdue on Saturday.
    run_morning(sessions, sender, settings, today=SAT)
    assert "Clean room" not in sender.sent[1][1]

    client.post(f"{page}/task/1/undo")
    assert "0 of 1 done" in client.get(page).text
    client.post(f"{page}/task/1/skip")
    assert "skipped" in client.get(page).text


def test_task_buttons_need_the_token_and_a_real_task(sessions, user, settings, sender):
    seed(sessions, user)
    run_morning(sessions, sender, settings, today=FRI)
    client = TestClient(create_app(settings, sessions, run_scheduler=False))
    assert client.post("/plan/wrong/2026-12-11/task/1/done").status_code == 404
    assert client.post("/plan/tok123/2026-12-11/task/999/done").status_code == 404
    assert client.post("/plan/tok123/2026-12-11/task/1/delete").status_code == 404
    assert "0 of 1 done" in client.get("/plan/tok123/2026-12-11").text
