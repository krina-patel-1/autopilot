"""Deployment settings and secrets, read from environment variables."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


@dataclass(frozen=True)
class Settings:
    database_url: str
    base_url: str
    plan_token: str
    delivery: str
    email_to: str
    email_from: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    config_path: str
    meals_path: str = "meals.yaml"
    workouts_path: str = "workouts.yaml"
    calendar_ics_url: str = ""
    anthropic_api_key: str = ""
    ai_model: str = "claude-haiku-5-5"
    oura_client_id: str = ""
    oura_client_secret: str = ""
    resend_api_key: str = ""
    brand_name: str = "Autopilot"
    contact_email: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from: str = ""
    twilio_to: str = ""


def normalize_database_url(raw: str) -> str:
    """Clean up a pasted database URL and name the Postgres driver.

    Tolerates stray whitespace and quotes. Errors never include the URL itself,
    because it contains the database password.
    """
    url = raw.strip().strip("'\"").strip()
    if not url:
        logging.getLogger(__name__).warning(
            "DATABASE_URL is empty: using a local SQLite file, which a redeploy erases"
        )
        return "sqlite:///autopilot.db"
    # Hosts often hand out postgres:// URLs; SQLAlchemy needs the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    try:
        make_url(url)
    except ArgumentError:
        if "${{" in url:
            hint = "it still contains an unresolved ${{...}} reference"
        else:
            hint = f"it is {len(url)} characters long and starts with {url[:8]!r}"
        raise RuntimeError(
            "DATABASE_URL is not a valid database address: " + hint
        ) from None
    return url


def load_settings() -> Settings:
    env = os.environ.get
    url = normalize_database_url(env("DATABASE_URL", ""))
    return Settings(
        database_url=url,
        base_url=env("BASE_URL", "http://localhost:8000").rstrip("/"),
        plan_token=env("PLAN_TOKEN", ""),
        delivery=env("DELIVERY", "console").strip().lower(),
        email_to=env("EMAIL_TO", ""),
        email_from=env("EMAIL_FROM", ""),
        smtp_host=env("SMTP_HOST", ""),
        smtp_port=int(env("SMTP_PORT", "587")),
        smtp_user=env("SMTP_USER", ""),
        smtp_password=env("SMTP_PASSWORD", ""),
        resend_api_key=env("RESEND_API_KEY", "").strip(),
        brand_name=env("BRAND_NAME", "").strip() or "Autopilot",
        contact_email=env("CONTACT_EMAIL", "").strip(),
        twilio_account_sid=env("TWILIO_ACCOUNT_SID", "").strip(),
        twilio_auth_token=env("TWILIO_AUTH_TOKEN", "").strip(),
        twilio_from=env("TWILIO_FROM", "").strip(),
        twilio_to=env("TWILIO_TO", "").strip(),
        meals_path=env("AUTOPILOT_MEALS", "meals.yaml"),
        workouts_path=env("AUTOPILOT_WORKOUTS", "workouts.yaml"),
        calendar_ics_url=env("CALENDAR_ICS_URL", "").strip().strip('"'),
        config_path=env("AUTOPILOT_CONFIG", "config.yaml"),
        anthropic_api_key=env("ANTHROPIC_API_KEY", "").strip(),
        ai_model=env("AI_MODEL", "").strip() or "claude-haiku-5-5",
        oura_client_id=env("OURA_CLIENT_ID", "").strip(),
        oura_client_secret=env("OURA_CLIENT_SECRET", "").strip(),
    )
