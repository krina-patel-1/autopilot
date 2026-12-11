"""Web app: health check and the private full-plan page."""

from __future__ import annotations

import html
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import date
from urllib.parse import parse_qs

import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from . import lifts, oura
from .challenges import ChallengeDay, set_item
from .challenges import status as challenge_status
from .db import make_session_factory
from .delivery import Sender, make_sender
from .jobs import local_today
from .legal import privacy_page, terms_page
from .models import DONE, MISSED, PENDING, SKIPPED, DailyPlan, LiftLog, TaskInstance, User
from .routines import mark_done, mark_skipped, reopen
from .scheduler import start_scheduler
from .settings import Settings, load_settings
from .workouts import WorkoutError, load_program

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta name="referrer" content="no-referrer">
<title>Plan for {day}</title>
<style>
body {{ font: 17px/1.5 system-ui, sans-serif; max-width: 34rem; margin: 2rem auto;
       padding: 0 1rem; color: #1c1c1c; background: #fafaf7; }}
h1 {{ font-size: 1.4rem; margin-bottom: .2rem; }} h2 {{ font-size: 1.05rem; margin-top: 1.6rem; }}
ul {{ list-style: none; padding: 0; }}
li {{ display: flex; align-items: center; gap: .5rem; padding: .55rem 0;
     border-bottom: 1px solid #e4e4de; }}
.name {{ flex: 1; }} .closed .name {{ color: #777; text-decoration: line-through; }}
.overdue {{ color: #b3261e; }} .muted {{ color: #666; }} .tag {{ font-size: .85rem; }}
form {{ margin: 0; }}
form.lift {{ display: flex; gap: .4rem; margin-top: .3rem; }}
input {{ font: inherit; font-size: .9rem; width: 5rem; padding: .3rem .5rem;
        border: 1px solid #bbb; border-radius: .5rem; background: #fff; color: inherit; }}
button {{ font: inherit; font-size: .9rem; padding: .35rem .7rem; border-radius: .5rem;
         border: 1px solid #bbb; background: #fff; color: inherit; cursor: pointer; }}
button.done {{ background: #1f6f43; border-color: #1f6f43; color: #fff; }}
@media (prefers-color-scheme: dark) {{
  body {{ background: #161616; color: #eaeaea; }} .overdue {{ color: #ff8a80; }}
  .muted {{ color: #9a9a9a; }} li {{ border-color: #2c2c2c; }}
  .closed .name {{ color: #8a8a8a; }}
  button {{ background: #222; border-color: #555; }}
  input {{ background: #222; border-color: #555; }}
  button.done {{ background: #2e8b57; border-color: #2e8b57; }} }}
</style></head><body>
<h1>{heading}</h1>
<p class="muted">{progress}</p>
<h2>Tasks</h2>
{tasks}
{checklist}
{health}
{events}
{workout}
{meals}
</body></html>"""


def _button(base: str, instance_id: int, action: str, label: str, css: str = "") -> str:
    cls = f' class="{css}"' if css else ""
    return (
        f'<form method="post" action="{base}/task/{instance_id}/{action}">'
        f"<button{cls}>{label}</button></form>"
    )


def _health(health: dict | None) -> str:
    if not health:
        return ""
    return f'<h2>Oura</h2><p class="muted">{html.escape(oura.describe(health))}</p>'


def _events(events: list | None) -> str:
    if events is None:
        return ""
    if not events:
        return '<h2>Calendar</h2><p class="muted">Nothing on the calendar.</p>'
    rows = "".join(
        f'<li><span class="name">{html.escape(event["title"])}</span>'
        f'<span class="muted tag">{html.escape(event["time"] or "all day")}</span></li>'
        for event in events
    )
    return f"<h2>Calendar</h2><ul>{rows}</ul>"


def _workout(workout: dict | None, base: str, lift_rows: dict | None = None) -> str:
    """lift_rows maps an exercise line to (suggestion, today's saved entry or None)."""
    if not workout:
        return '<h2>Workout</h2><p class="muted">No workout planned for this day.</p>'
    if not workout["exercises"]:
        return f'<h2>Workout</h2><p class="muted">{html.escape(workout["summary"])}</p>'
    items = []
    for line in workout["exercises"]:
        extra = ""
        if lift_rows and line in lift_rows:
            hint, saved = lift_rows[line]
            weight = f"{saved.weight:g}" if saved else ""
            reps = str(saved.reps) if saved else ""
            extra = (
                f'<br><span class="muted tag">{html.escape(hint)}</span>'
                f'<form class="lift" method="post" action="{base}/lift">'
                f'<input type="hidden" name="exercise" value="{html.escape(line)}">'
                f'<input name="weight" inputmode="decimal" placeholder="weight" '
                f'value="{weight}" aria-label="weight">'
                f'<input name="reps" inputmode="numeric" placeholder="reps" '
                f'value="{reps}" aria-label="reps">'
                f'<button>{"Update" if saved else "Log"}</button></form>'
            )
        items.append(f'<li><span class="name">{html.escape(line)}{extra}</span></li>')
    rows = "".join(items)
    targets = " · ".join(html.escape(target) for target in workout.get("targets") or [])
    note = f'<p class="muted">{targets}</p>' if targets else ""
    return f"<h2>Workout: {html.escape(workout['name'])}</h2>{note}<ul>{rows}</ul>"


def _meals(meals: dict | None) -> str:
    if not meals:
        return '<h2>Meals</h2><p class="muted">No meal plan for this day.</p>'
    rows = "".join(
        f'<li><span class="name"><span class="muted tag">{html.escape(item["slot"])}</span><br>'
        f'{html.escape(item["name"])}</span>'
        f'<span class="muted tag">{item["protein_g"]} g</span></li>'
        for item in meals["items"]
    )
    by = " Arranged by Claude, checked by the rules." if meals.get("source") == "claude" else ""
    return (
        "<h2>Meals</h2>"
        f'<p class="muted">{meals["protein_g"]} g protein, about {meals["calories"]} kcal. '
        f"Macros are estimates.{by}</p>"
        f"<ul>{rows}</ul>"
    )


def _checklist(challenge: ChallengeDay | None, base: str) -> str:
    if challenge is None:
        return ""
    name = html.escape(challenge.name)
    if challenge.state == "upcoming":
        start = challenge.start_date
        when = f"{start.strftime('%A, %B')} {start.day}"
        return f'<h2>{name}</h2><p class="muted">Starts {when}.</p>'
    if challenge.state == "complete":
        return f'<h2>{name}</h2><p class="muted">Complete. All {challenge.total_days} days.</p>'
    items = []
    for item in challenge.items:
        label = html.escape(item.label)
        if item.done:
            items.append(
                f'<li class="closed"><span class="name">{label}</span>'
                f'<span class="muted tag">done</span>'
                f'<form method="post" action="{base}/check/{item.key}/undo">'
                "<button>Undo</button></form></li>"
            )
        else:
            items.append(
                f'<li><span class="name">{label}</span>'
                f'<form method="post" action="{base}/check/{item.key}/done">'
                '<button class="done">Done</button></form></li>'
            )
    reset = " Streak reset: yesterday had open items." if challenge.reset else ""
    if not challenge.reset_on_miss and challenge.day > 1:
        reset = f" {challenge.full_days} of {challenge.day - 1} earlier days complete."
    done = len(challenge.items) - len(challenge.open_items)
    return (
        f"<h2>{name}: day {challenge.day} of {challenge.total_days}</h2>"
        f'<p class="muted">{done} of {len(challenge.items)} done.{reset}</p>'
        "<ul>" + "".join(items) + "</ul>"
    )


def _render(
    plan: DailyPlan, statuses: dict[int, str], base: str, challenge: ChallengeDay | None = None,
    lift_rows: dict | None = None,
) -> str:
    """base is the page's own address; task buttons post beneath it."""
    done = 0
    items = []
    for task in plan.tasks:
        instance_id = task["instance_id"]
        status = statuses.get(instance_id, PENDING)
        when = f"{html.escape(task['time'])} " if task.get("time") else ""
        name = f"{when}{html.escape(task['title'])}"
        if status == PENDING:
            n = task["days_overdue"]
            note = (
                f' <span class="overdue tag">overdue {n} day{"s" if n != 1 else ""}</span>'
                if n
                else ""
            )
            items.append(
                f'<li><span class="name">{name}{note}</span>'
                + _button(base, instance_id, "done", "Done", "done")
                + _button(base, instance_id, "skip", "Skip")
                + "</li>"
            )
        else:
            done += status == DONE
            label = {DONE: "done", SKIPPED: "skipped", MISSED: "missed"}.get(status, status)
            undo = "" if status == MISSED else _button(base, instance_id, "undo", "Undo")
            items.append(
                f'<li class="closed"><span class="name">{name}</span>'
                f'<span class="muted tag">{label}</span>{undo}</li>'
            )
    if items:
        tasks = "<ul>" + "".join(items) + "</ul>"
        progress = f"{done} of {len(items)} done"
    else:
        tasks = '<p class="muted">Nothing due.</p>'
        progress = ""
    heading = f"{plan.date.strftime('%A, %B')} {plan.date.day}"
    return PAGE.format(
        day=plan.date.isoformat(),
        heading=heading,
        tasks=tasks,
        progress=progress,
        checklist=_checklist(challenge, base),
        health=_health(plan.health),
        events=_events(plan.events),
        workout=_workout(plan.workout, base, lift_rows),
        meals=_meals(plan.meals),
    )


def create_app(
    settings: Settings | None = None,
    sessions: sessionmaker[Session] | None = None,
    sender: Sender | None = None,
    run_scheduler: bool = True,
) -> FastAPI:
    settings = settings or load_settings()
    sessions = sessions or make_session_factory(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        scheduler = None
        if run_scheduler:
            scheduler = start_scheduler(sessions, sender or make_sender(settings), settings)
        yield
        if scheduler:
            scheduler.shutdown(wait=False)

    app = FastAPI(title="Autopilot", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)

    def check_token(token: str) -> None:
        # With no token configured the page is closed, never open.
        if not settings.plan_token or not secrets.compare_digest(
            token.encode(), settings.plan_token.encode()
        ):
            raise HTTPException(status_code=404)

    def first_user(session: Session) -> User:
        user = session.scalars(select(User).order_by(User.id)).first()
        if user is None:
            raise HTTPException(status_code=404)
        return user

    def lift_options() -> dict:
        try:
            return lifts.settings(load_program(settings.workouts_path))
        except (OSError, WorkoutError, yaml.YAMLError):
            return lifts.settings(None)

    def lift_rows(session: Session, user_id: int, plan: DailyPlan) -> dict:
        """For each loggable exercise in the day's workout: the hint and today's entry."""
        options, rows = lift_options(), {}
        for line in (plan.workout or {}).get("exercises", []):
            target = lifts.parse(line)
            if target is None:
                continue
            saved = session.scalar(
                select(LiftLog).where(
                    LiftLog.user_id == user_id, LiftLog.date == plan.date,
                    LiftLog.exercise == target.key,
                )
            )
            past = lifts.history(session, user_id, target.key, plan.date)
            rows[line] = (lifts.suggest(target, past, plan.date, options), saved)
        return rows

    def show(day: date | None) -> HTMLResponse:
        with sessions() as session:
            user = first_user(session)
            day = day or local_today(user)
            plan = session.scalar(
                select(DailyPlan).where(DailyPlan.user_id == user.id, DailyPlan.date == day)
            )
            if plan is None:
                raise HTTPException(status_code=404, detail="No plan for that day")
            ids = [task["instance_id"] for task in plan.tasks]
            statuses = dict(
                session.execute(
                    select(TaskInstance.id, TaskInstance.status).where(TaskInstance.id.in_(ids))
                ).all()
            )
            base = f"/plan/{settings.plan_token}/{day.isoformat()}"
            challenge = challenge_status(session, user.id, day)
            return HTMLResponse(
                _render(plan, statuses, base, challenge, lift_rows(session, user.id, plan)),
                headers={"Cache-Control": "no-store"},
            )

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/privacy", response_class=HTMLResponse)
    def privacy() -> str:
        return privacy_page(settings.brand_name, settings.contact_email)

    @app.get("/terms", response_class=HTMLResponse)
    def terms() -> str:
        return terms_page(settings.brand_name, settings.contact_email)

    @app.get("/test-message/{token}")
    def test_message(token: str) -> dict:
        """Send a test message now, to check delivery without waiting for morning."""
        check_token(token)
        try:
            (sender or make_sender(settings)).send(
                "Autopilot test", "Delivery works. Your plan will arrive at the morning time."
            )
        except Exception as exc:  # noqa: BLE001 - shown to the owner, who holds the token
            raise HTTPException(status_code=502, detail=str(exc)) from None
        return {"sent": True, "delivery": settings.delivery}

    oura_states: set[str] = set()  # one-time values that tie a callback to a connect click

    @app.get("/oura/connect/{token}")
    def oura_connect(token: str) -> RedirectResponse:
        check_token(token)
        if not oura.configured(settings):
            raise HTTPException(status_code=404, detail="Oura is not set up")
        state = secrets.token_urlsafe(24)
        oura_states.add(state)
        return RedirectResponse(oura.authorize_url(settings, state), status_code=303)

    @app.get("/oura/callback", response_class=HTMLResponse)
    def oura_callback(code: str = "", state: str = "") -> HTMLResponse:
        if not code or state not in oura_states:
            raise HTTPException(status_code=404)
        oura_states.discard(state)
        try:
            with sessions() as session:
                oura.connect(session, first_user(session).id, settings, code)
        except HTTPException:
            raise
        except Exception as exc:
            logging.getLogger(__name__).error("Oura connect failed: %s", type(exc).__name__)
            return HTMLResponse("<p>Oura did not connect. Open the connect link again.</p>",
                                status_code=502)
        return HTMLResponse("<p>Oura is connected. Scores will appear in tomorrow's plan.</p>")

    @app.get("/plan/{token}", response_class=HTMLResponse)
    def plan_today(token: str) -> HTMLResponse:
        check_token(token)
        return show(None)

    @app.get("/plan/{token}/{day}", response_class=HTMLResponse)
    def plan_on(token: str, day: date) -> HTMLResponse:
        check_token(token)
        return show(day)

    actions = {"done": mark_done, "skip": mark_skipped, "undo": reopen}

    @app.post("/plan/{token}/{day}/task/{instance_id}/{action}")
    def update_task(token: str, day: date, instance_id: int, action: str) -> RedirectResponse:
        check_token(token)
        if action not in actions:
            raise HTTPException(status_code=404)
        with sessions() as session:
            user = first_user(session)
            instance = session.get(TaskInstance, instance_id)
            if instance is None or instance.user_id != user.id:
                raise HTTPException(status_code=404)
            if instance.status != MISSED:  # a missed task was replaced by a newer one
                actions[action](session, instance_id)
                session.commit()
        return RedirectResponse(f"/plan/{token}/{day.isoformat()}", status_code=303)

    @app.post("/plan/{token}/{day}/lift")
    async def log_lift(token: str, day: date, request: Request) -> RedirectResponse:
        check_token(token)
        form = parse_qs((await request.body())[:2000].decode(errors="replace"))
        line = (form.get("exercise") or [""])[0]
        try:
            weight = float((form.get("weight") or [""])[0])
            reps = int((form.get("reps") or [""])[0])
        except ValueError:
            raise HTTPException(status_code=400, detail="Enter a weight and reps") from None
        with sessions() as session:
            user = first_user(session)
            plan = session.scalar(
                select(DailyPlan).where(DailyPlan.user_id == user.id, DailyPlan.date == day)
            )
            target = lifts.parse(line)
            # Only exercises that are in that day's workout can be logged.
            if plan is None or target is None or line not in (plan.workout or {}).get(
                "exercises", []
            ):
                raise HTTPException(status_code=404)
            try:
                lifts.log(session, user.id, day, target, weight, reps)
            except ValueError:
                raise HTTPException(status_code=400, detail="Weight or reps out of range") from None
            session.commit()
        return RedirectResponse(f"/plan/{token}/{day.isoformat()}", status_code=303)

    @app.post("/plan/{token}/{day}/check/{key}/{action}")
    def update_check(token: str, day: date, key: str, action: str) -> RedirectResponse:
        check_token(token)
        if action not in ("done", "undo"):
            raise HTTPException(status_code=404)
        with sessions() as session:
            user = first_user(session)
            challenge = challenge_status(session, user.id, day)
            if challenge is None or challenge.state != "active" or day > local_today(user):
                raise HTTPException(status_code=404)
            try:
                set_item(session, challenge.challenge_id, day, key, action == "done")
            except LookupError:
                raise HTTPException(status_code=404) from None
            session.commit()
        return RedirectResponse(f"/plan/{token}/{day.isoformat()}", status_code=303)

    return app


def app() -> FastAPI:
    """Factory for uvicorn: uvicorn autopilot.main:app --factory"""
    logging.basicConfig(level=logging.INFO)
    return create_app()
