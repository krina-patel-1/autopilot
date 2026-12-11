"""Today's appointments from a private calendar feed (an iCal link).

The link is a secret: it is read from the CALENDAR_ICS_URL variable and is never
logged or shown. A calendar problem never blocks the plan.
"""

from __future__ import annotations

import logging
import urllib.request
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events

log = logging.getLogger(__name__)

MAX_BYTES = 5_000_000
MAX_EVENTS = 20


def fetch(url: str, timeout: float = 10) -> bytes:
    url = url.strip().replace("webcal://", "https://", 1)
    if not url.startswith("https://"):
        raise ValueError("calendar link must start with https://")
    request = urllib.request.Request(url, headers={"User-Agent": "autopilot"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return response.read(MAX_BYTES + 1)[:MAX_BYTES]


def events_on(ics: bytes, day: date, timezone: str) -> list[dict]:
    """Events that touch this local date, all-day ones first, then by start time."""
    zone = ZoneInfo(timezone)
    start = datetime.combine(day, time.min, zone)
    end = start + timedelta(days=1)
    found = []
    for event in recurring_ical_events.of(icalendar.Calendar.from_ical(ics)).between(start, end):
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            continue
        begins = event["DTSTART"].dt
        title = str(event.get("SUMMARY", "")).strip() or "Busy"
        if isinstance(begins, datetime):
            if begins.tzinfo is None:
                begins = begins.replace(tzinfo=zone)
            local = begins.astimezone(zone)
            if local.date() < day:
                found.append((0, "", "", title))  # started earlier, still running
            else:
                label = local.strftime("%I:%M %p").lstrip("0")
                found.append((1, local.strftime("%H:%M"), label, title))
        else:
            found.append((0, "", "", title))
    found.sort()
    return [{"time": label, "title": title} for _, _, label, title in found[:MAX_EVENTS]]


def todays_events(url: str, day: date, timezone: str) -> list[dict] | None:
    """None when no calendar is connected or it could not be read."""
    if not url:
        return None
    try:
        return events_on(fetch(url), day, timezone)
    except Exception as exc:  # the URL is a secret, so log only the kind of failure
        log.error("calendar could not be read: %s", type(exc).__name__)
        return None


def label(event: dict) -> str:
    return f"{event['time']} {event['title']}" if event["time"] else event["title"]
