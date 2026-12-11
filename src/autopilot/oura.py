"""Oura Ring: connect once with OAuth, then read the daily scores each morning.

Oura no longer issues personal access tokens, so the app uses the OAuth
authorization-code flow. Tokens are kept in the database and refreshed when they
near expiry (refresh tokens are single-use, so the new one is always saved).
An Oura problem never blocks the plan.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import OuraToken
from .settings import Settings

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
API = "https://api.ouraring.com/v2/usercollection"
SCOPE = "daily"

# (method, url, form fields or None, bearer token or None) -> parsed JSON
Http = Callable[[str, str, dict | None, str | None], dict]


def http(method: str, url: str, form: dict | None = None, bearer: str | None = None) -> dict:
    data = urllib.parse.urlencode(form).encode() if form else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("User-Agent", "autopilot")
    if bearer:
        request.add_header("Authorization", f"Bearer {bearer}")
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310
        return json.loads(response.read())


def configured(settings: Settings) -> bool:
    return bool(settings.oura_client_id and settings.oura_client_secret)


def redirect_uri(settings: Settings) -> str:
    return f"{settings.base_url}/oura/callback"


def authorize_url(settings: Settings, state: str) -> str:
    query = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": settings.oura_client_id,
        "redirect_uri": redirect_uri(settings),
        "scope": SCOPE,
        "state": state,
    })
    return f"{AUTHORIZE_URL}?{query}"


def _save(session: Session, user_id: int, payload: dict) -> OuraToken:
    row = session.scalar(select(OuraToken).where(OuraToken.user_id == user_id))
    if row is None:
        row = OuraToken(user_id=user_id)
        session.add(row)
    row.access_token = payload["access_token"]
    row.refresh_token = payload.get("refresh_token") or row.refresh_token
    row.expires_at = datetime.now(UTC) + timedelta(seconds=int(payload.get("expires_in", 3600)))
    session.commit()  # the old refresh token is dead now, so keep the new one at once
    return row


def connect(session: Session, user_id: int, settings: Settings, code: str,
            call: Http = http) -> None:
    """Finish the OAuth flow: swap the one-time code for tokens and store them."""
    payload = call("POST", TOKEN_URL, {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(settings),
        "client_id": settings.oura_client_id,
        "client_secret": settings.oura_client_secret,
    }, None)
    _save(session, user_id, payload)


def _access_token(session: Session, user_id: int, settings: Settings, call: Http) -> str | None:
    row = session.scalar(select(OuraToken).where(OuraToken.user_id == user_id))
    if row is None:
        return None
    expires = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
    if expires - datetime.now(UTC) < timedelta(days=1) and row.refresh_token:
        row = _save(session, user_id, call("POST", TOKEN_URL, {
            "grant_type": "refresh_token",
            "refresh_token": row.refresh_token,
            "client_id": settings.oura_client_id,
            "client_secret": settings.oura_client_secret,
        }, None))
    return row.access_token


def _for_day(call: Http, token: str, kind: str, day: date) -> dict:
    """The one record for this day, or {} when the ring has not synced it yet."""
    query = urllib.parse.urlencode({
        "start_date": (day - timedelta(days=1)).isoformat(),
        "end_date": (day + timedelta(days=1)).isoformat(),
    })
    rows = call("GET", f"{API}/{kind}?{query}", None, token).get("data") or []
    return next((row for row in rows if row.get("day") == day.isoformat()), {})


def daily_summary(session: Session, user_id: int, settings: Settings, today: date,
                  call: Http = http) -> dict | None:
    """Last night's sleep and today's readiness scores, and yesterday's steps.

    None when Oura is not connected or cannot be read. Scores the ring has not
    synced yet are simply left out.
    """
    if not configured(settings):
        return None
    try:
        token = _access_token(session, user_id, settings, call)
        if token is None:
            return None
        found = {
            "sleep": _for_day(call, token, "daily_sleep", today).get("score"),
            "readiness": _for_day(call, token, "daily_readiness", today).get("score"),
            "steps": _for_day(call, token, "daily_activity", today - timedelta(days=1)).get(
                "steps"
            ),
        }
    except Exception as exc:  # tokens are secrets, so log only the kind of failure
        log.error("Oura could not be read: %s", type(exc).__name__)
        session.rollback()
        return None
    summary = {key: int(value) for key, value in found.items() if isinstance(value, int | float)}
    return summary or None


def describe(health: dict) -> str:
    parts = []
    if "sleep" in health:
        parts.append(f"sleep {health['sleep']}")
    if "readiness" in health:
        parts.append(f"readiness {health['readiness']}")
    if "steps" in health:
        parts.append(f"{health['steps']:,} steps yesterday")
    return ", ".join(parts)
