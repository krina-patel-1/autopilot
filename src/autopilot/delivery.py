"""Message delivery: WhatsApp, email, or the console for local work."""

from __future__ import annotations

import base64
import json
import logging
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from typing import Protocol

from .settings import Settings

log = logging.getLogger(__name__)


class Sender(Protocol):
    def send(self, subject: str, body: str) -> None: ...


class ConsoleSender:
    def send(self, subject: str, body: str) -> None:
        print(f"--- {subject} ---\n{body}\n---", flush=True)


class EmailSender:
    def __init__(self, settings: Settings) -> None:
        missing = [
            name
            for name in ("email_to", "email_from", "smtp_host")
            if not getattr(settings, name)
        ]
        if missing:
            raise RuntimeError(
                "email delivery needs " + ", ".join(m.upper() for m in missing)
            )
        self.settings = settings

    def send(self, subject: str, body: str) -> None:
        s = self.settings
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = s.email_from
        msg["To"] = s.email_to
        msg.set_content(body)
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)


class ResendSender:
    """Email through the Resend web API, for hosts that block outgoing SMTP."""

    URL = "https://api.resend.com/emails"

    def __init__(self, settings: Settings) -> None:
        missing = [
            name
            for name in ("resend_api_key", "email_to", "email_from")
            if not getattr(settings, name)
        ]
        if missing:
            raise RuntimeError(
                "resend delivery needs " + ", ".join(m.upper() for m in missing)
            )
        self.settings = settings

    def send(self, subject: str, body: str) -> None:
        s = self.settings
        payload = {"from": s.email_from, "to": [s.email_to], "subject": subject, "text": body}
        request = urllib.request.Request(
            self.URL,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {s.resend_api_key}",
                "Content-Type": "application/json",
                "User-Agent": "autopilot/0.1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            raise RuntimeError(f"Resend refused the email ({exc.code}): {detail}") from None


class WhatsAppSender:
    """WhatsApp through the Twilio Messages API."""

    def __init__(self, settings: Settings) -> None:
        missing = [
            name
            for name in ("twilio_account_sid", "twilio_auth_token", "twilio_from", "twilio_to")
            if not getattr(settings, name)
        ]
        if missing:
            raise RuntimeError(
                "whatsapp delivery needs " + ", ".join(m.upper() for m in missing)
            )
        self.settings = settings

    @staticmethod
    def _address(number: str) -> str:
        number = number.replace(" ", "")
        return number if number.startswith("whatsapp:") else f"whatsapp:{number}"

    def send(self, subject: str, body: str) -> None:
        s = self.settings
        form = urllib.parse.urlencode(
            {
                "From": self._address(s.twilio_from),
                "To": self._address(s.twilio_to),
                "Body": body,
            }
        ).encode()
        url = f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid}/Messages.json"
        credentials = f"{s.twilio_account_sid}:{s.twilio_auth_token}".encode()
        request = urllib.request.Request(
            url,
            data=form,
            headers={
                "Authorization": "Basic " + base64.b64encode(credentials).decode(),
                "User-Agent": "autopilot/0.1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            raise RuntimeError(f"Twilio refused the message ({exc.code}): {detail}") from None


class MultiSender:
    """Send through several channels. Fails only if every channel fails."""

    def __init__(self, senders: dict[str, Sender]) -> None:
        self.senders = senders

    def send(self, subject: str, body: str) -> None:
        errors = []
        for name, sender in self.senders.items():
            try:
                sender.send(subject, body)
            except Exception as exc:  # noqa: BLE001 - one channel must not block the others
                log.error("%s delivery failed: %s", name, exc)
                errors.append(f"{name}: {exc}")
        if len(errors) == len(self.senders):
            raise RuntimeError("; ".join(errors))


_SENDERS = {
    "console": lambda settings: ConsoleSender(),
    "email": EmailSender,
    "resend": ResendSender,
    "whatsapp": WhatsAppSender,
}


def make_sender(settings: Settings) -> Sender:
    """DELIVERY names one channel, or several separated by commas."""
    names = [name.strip() for name in settings.delivery.split(",") if name.strip()]
    unknown = [name for name in names if name not in _SENDERS]
    if unknown or not names:
        raise RuntimeError(
            f"unknown DELIVERY value {settings.delivery!r}; use one or more of {sorted(_SENDERS)}"
        )
    senders = {name: _SENDERS[name](settings) for name in dict.fromkeys(names)}
    if len(senders) == 1:
        return next(iter(senders.values()))
    return MultiSender(senders)
