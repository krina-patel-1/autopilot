import dataclasses
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from autopilot import ai_meals, jobs, oura
from autopilot.jobs import plan_meals, run_morning
from autopilot.main import create_app
from autopilot.meals import DietRules, build_day, load_meals, validate_day
from autopilot.models import OuraToken

REPO = Path(__file__).resolve().parent.parent
LIBRARY = load_meals(REPO / "meals.yaml")
RULES = DietRules.from_config(
    {"rules": ["vegetarian", "no eggs"], "protein_floor_g": 130, "calorie_target": 1700}
)
MONDAY = date(2026, 12, 14)
SUNDAY = date(2026, 12, 13)


class FakeClaude:
    """Stands in for the Anthropic client; records the request and replays an answer."""

    def __init__(self, answer=None, stop_reason="end_turn", error=None):
        self.answer, self.stop_reason, self.error, self.request = answer, stop_reason, error, None
        self.messages = self

    def create(self, **kwargs):
        self.request = kwargs
        if self.error:
            raise self.error
        text = self.answer if isinstance(self.answer, str) else json.dumps(self.answer)
        return SimpleNamespace(
            stop_reason=self.stop_reason, content=[SimpleNamespace(type="text", text=text)]
        )


def arrange(client, day=MONDAY, baseline=None):
    baseline = baseline or build_day(LIBRARY, RULES, day)
    return ai_meals.arrange(LIBRARY, RULES, day, baseline, ["Rajma"], "key", "m", client=client)


def as_answer(plan):
    return {
        "breakfast": plan[0].name, "lunch": plan[1].name, "dinner": plan[2].name,
        "snacks": [m.name for m in plan[3:]],
    }


def test_a_valid_answer_from_claude_is_used():
    # Another valid day with the same prepped breakfast and lunch stands in for Claude's pick.
    baseline = build_day(LIBRARY, RULES, MONDAY)
    other = next(
        plan
        for n in range(1, 5)
        if (plan := build_day(LIBRARY, RULES, MONDAY + timedelta(days=n)))[2] != baseline[2]
    )
    client = FakeClaude(as_answer(other))
    plan = arrange(client, baseline=baseline)
    assert [m.name for m in plan] == [m.name for m in other]
    assert validate_day(plan, RULES, LIBRARY) == []
    sent = json.loads(client.request["messages"][0]["content"])
    assert sent["fixed"] == {"breakfast": baseline[0].name, "lunch": baseline[1].name}
    assert sent["calorie_range"] == [1530, 1870] and sent["eaten_recently"] == ["Rajma"]
    schema = client.request["output_config"]["format"]["schema"]
    assert baseline[2].name in schema["properties"]["dinner"]["enum"]
    assert set(sent) == {"weekday", "protein_floor_g", "calorie_target", "calorie_range",
                         "max_snacks", "fixed", "eaten_recently", "library"}  # nothing personal


def test_bad_answers_fall_back_to_the_built_in_plan():
    baseline = build_day(LIBRARY, RULES, MONDAY)
    too_little = {**as_answer(baseline), "snacks": [],
                  "dinner": min((m for m in LIBRARY if m.slot == "dinner"),
                                key=lambda m: m.protein_g).name}
    invented = {**as_answer(baseline), "dinner": "Steak"}
    weekend = build_day(LIBRARY, RULES, SUNDAY)
    swapped = {**as_answer(baseline), "breakfast": next(
        m.name for m in LIBRARY if m.slot == "breakfast" and m.name != baseline[0].name)}
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    for client in (
        FakeClaude(too_little),                       # under the protein floor
        FakeClaude(invented),                         # not in the library
        FakeClaude(swapped),                          # changed the prepped breakfast
        FakeClaude("not json"),
        FakeClaude(as_answer(baseline), stop_reason="refusal"),
        FakeClaude(error=anthropic.APIConnectionError(request=request)),
    ):
        assert arrange(client, baseline=baseline) is None
    assert arrange(FakeClaude(as_answer(weekend)), day=SUNDAY) is not None


def test_plan_records_who_arranged_the_meals(settings, monkeypatch):
    real = dataclasses.replace(settings, meals_path=str(REPO / "meals.yaml"),
                               config_path=str(REPO / "config.yaml"))
    assert plan_meals(real, MONDAY)["source"] == "rules"      # no key: Claude is never called
    with_key = dataclasses.replace(real, anthropic_api_key="key")
    monkeypatch.setattr(ai_meals, "arrange", lambda *a, **k: None)
    assert plan_meals(with_key, MONDAY)["source"] == "rules"  # fallback
    monkeypatch.setattr(ai_meals, "arrange", lambda library, rules, day, plan, *a, **k: plan)
    assert plan_meals(with_key, MONDAY)["source"] == "claude"


class FakeOura:
    def __init__(self):
        self.calls, self.fail = [], False

    def __call__(self, method, url, form, bearer):
        self.calls.append((method, url, form, bearer))
        if self.fail:
            raise OSError("down")
        if method == "POST":
            n = sum(1 for c in self.calls if c[0] == "POST")
            return {"access_token": f"access{n}", "refresh_token": f"refresh{n}",
                    "expires_in": 2591999}
        if "daily_sleep" in url:
            return {"data": [{"day": "2026-12-13", "score": 60},
                             {"day": "2026-12-14", "score": 82}]}
        if "daily_readiness" in url:
            return {"data": [{"day": "2026-12-14", "score": 77}]}
        return {"data": [{"day": "2026-12-13", "steps": 10432}, {"day": "2026-12-14", "steps": 5}]}


@pytest.fixture
def oura_settings(settings):
    return dataclasses.replace(settings, oura_client_id="cid", oura_client_secret="shh")


def test_oura_connect_then_daily_summary(sessions, user, oura_settings):
    fake = FakeOura()
    with sessions() as s:
        assert oura.daily_summary(s, user.id, oura_settings, MONDAY, fake) is None  # not connected
        oura.connect(s, user.id, oura_settings, "code123", fake)
        assert fake.calls[-1][2]["redirect_uri"] == "https://example.test/oura/callback"
        summary = oura.daily_summary(s, user.id, oura_settings, MONDAY, fake)
    assert summary == {"sleep": 82, "readiness": 77, "steps": 10432}
    assert oura.describe(summary) == "sleep 82, readiness 77, 10,432 steps yesterday"
    assert all(call[3] == "access1" for call in fake.calls if call[0] == "GET")


def test_oura_refreshes_near_expiry_and_keeps_the_new_refresh_token(
    sessions, user, oura_settings
):
    fake = FakeOura()
    with sessions() as s:
        oura.connect(s, user.id, oura_settings, "code123", fake)
        row = s.scalar(select(OuraToken))
        row.expires_at = datetime.now(UTC) + timedelta(hours=2)
        s.commit()
        oura.daily_summary(s, user.id, oura_settings, MONDAY, fake)
        row = s.scalar(select(OuraToken))
        assert (row.access_token, row.refresh_token) == ("access2", "refresh2")
        refresh = [c for c in fake.calls if c[0] == "POST"][-1][2]
        assert refresh["grant_type"] == "refresh_token" and refresh["refresh_token"] == "refresh1"


def test_oura_failure_never_blocks_the_plan(sessions, user, oura_settings, sender, monkeypatch):
    fake = FakeOura()
    with sessions() as s:
        oura.connect(s, user.id, oura_settings, "code123", fake)
    fake.fail = True
    monkeypatch.setattr(oura, "http", fake)
    monkeypatch.setattr(
        jobs.oura, "daily_summary",
        lambda session, uid, st, today: oura.__dict__["_real"](session, uid, st, today, fake),
    )
    assert run_morning(sessions, sender, oura_settings, today=MONDAY) is True
    assert "Oura:" not in sender.sent[0][1]


oura._real = oura.daily_summary


def test_oura_in_the_message_and_connect_routes(sessions, user, oura_settings, sender, monkeypatch):
    fake = FakeOura()
    monkeypatch.setattr(oura, "http", fake)
    app = TestClient(create_app(oura_settings, sessions, run_scheduler=False))
    assert app.get("/oura/connect/wrong", follow_redirects=False).status_code == 404
    assert app.get("/oura/callback?code=x&state=guess").status_code == 404
    go = app.get("/oura/connect/tok123", follow_redirects=False)
    target = go.headers["location"]
    assert target.startswith("https://cloud.ouraring.com/oauth/authorize?")
    assert "client_id=cid" in target and "shh" not in target and "scope=daily" in target
    state = target.split("state=")[1]
    monkeypatch.setattr(oura, "connect",
                        lambda session, uid, st, code: oura.__dict__["_connect"](
                            session, uid, st, code, fake))
    assert "connected" in app.get(f"/oura/callback?code=abc&state={state}").text
    assert app.get(f"/oura/callback?code=abc&state={state}").status_code == 404  # one use
    monkeypatch.setattr(
        jobs.oura, "daily_summary",
        lambda session, uid, st, today: oura.__dict__["_real"](session, uid, st, today, fake),
    )
    run_morning(sessions, sender, oura_settings, today=MONDAY)
    assert "Oura: sleep 82, readiness 77, 10,432 steps yesterday" in sender.sent[0][1]
    assert "readiness 77" in app.get("/plan/tok123/2026-12-14").text


oura._connect = oura.connect
