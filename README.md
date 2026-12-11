# Autopilot

A personal assistant that sends you a complete plan every morning. You set your
routines, rules and goals once in `config.yaml`; it remembers, plans and follows up.

The settings in this repository are examples; a private copy runs with real ones.

**Status: in daily use.** Built with Claude Code; design, rules and testing directed by the author.

## What works now

- **Workouts.** The weekly program in `workouts.yaml`; each day's session is in the plan.
- **Calendar.** Today's appointments from a private iCal link (`CALENDAR_ICS_URL`).
- **Claude meal arranging.** With `ANTHROPIC_API_KEY` set, Claude picks the day's meals from the
  library; the same validator checks the answer and the built-in plan is the fallback.
- **Oura Ring.** OAuth connect at `/oura/connect/<token>`; sleep, readiness and steps in the plan.
- **Lift log and progression.** Log weight and reps on the plan page; the next session suggests
  more reps, more weight, or easing back in after a long break.
- **Routines engine.** Repeat rules: daily, weekly on one or more days, monthly on a date,
  yearly, every N days. A missed task rolls forward marked overdue until it is done,
  skipped, or the routine comes due again.
- **Morning message.** Sent at your set time in your timezone, once per day even if the
  app restarts. Delivered by email; WhatsApp through Twilio is supported.
- **Full-plan page.** Reachable only through a link containing a secret token. Tasks and
  checklist items are marked done, skipped or undone there.
- **Challenge mode.** A daily checklist with a day count. Presets: 75 Soft (days count
  up) and 75 Hard (a missed item sends the count back to day 1). Routines that a
  checklist item covers can pause while the challenge runs.
- **Evening check-in.** Lists the tasks and checklist items still open.
- **Meal planner.** Builds each day from `meals.yaml` inside the diet rules: forbidden
  ingredients, protein floor and optional calorie target. Every plan passes a validator.
  Weekday breakfasts and lunches repeat to match a weekly meal prep.
- **Failure alert.** If the morning job errors, a short fallback message is sent.

```
Good morning. Sat plan:
Tasks: Clean room (overdue 1 day), Laundry (due today)
Full plan: <link>
```

## How it fits together

```
config.yaml ──sync──▶ database (users, routines, task_instances, daily_plans)
                            │
scheduler (morning time) ──▶ routines engine ──▶ plan ──▶ email
                                                   │
                                  FastAPI ◀────────┘  /plan/<token>/<date>
```

| File | Job |
| --- | --- |
| `recurrence.py` | Repeat-rule date logic, no database |
| `routines.py` | Creates dated task instances, rolls missed ones forward |
| `jobs.py` | Morning and evening jobs: build, save, send once |
| `challenges.py` | Checklist presets, day count and streak reset |
| `scheduler.py` | Fires both jobs at their times; catches up after a restart |
| `delivery.py` | Email, WhatsApp and console senders |
| `main.py` | Health check and the private plan page |
| `config.py` | Validates `config.yaml` and syncs it into the database |

## Run it locally

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # then export the values, or set them in your shell
autopilot sync              # load config.yaml into the database
autopilot morning           # build and send today's plan now
autopilot tasks             # list open tasks; `autopilot done 3`, `autopilot skip 3`
uvicorn autopilot.main:app --factory
pytest
```

With no settings it uses a local SQLite file and prints messages to the console.

## Deploy

Start command and health check live in `railway.json`.

Run a single instance: the scheduler lives inside the web process. Set the variables in
`.env.example` as host environment variables, with `DATABASE_URL` pointing at hosted
Postgres and `DELIVERY=email`. Tables are created on first start.

## Scope

Autopilot is a planner. It is not a coach and does not give medical advice.
