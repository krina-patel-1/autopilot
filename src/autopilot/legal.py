# ruff: noqa: E501
"""Public Privacy Policy and Terms pages, required for text-message registration.

The brand name and contact address come from settings, so nothing personal is
stored in the repository.
"""

from __future__ import annotations

import html

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} | {brand}</title>
<style>
body {{ font: 17px/1.6 system-ui, sans-serif; max-width: 40rem; margin: 2rem auto;
       padding: 0 1rem; color: #1c1c1c; background: #fafaf7; }}
h1 {{ font-size: 1.6rem; }} h2 {{ font-size: 1.1rem; margin-top: 1.8rem; }}
@media (prefers-color-scheme: dark) {{
  body {{ background: #161616; color: #eaeaea; }} a {{ color: #9ec1ff; }} }}
</style></head><body>
<h1>{title}</h1>
<p><strong>{brand}</strong> &middot; Autopilot personal planning reminders</p>
{body}
</body></html>"""

_PRIVACY = """
<p>Autopilot is a personal planning application operated by {brand}. It sends a daily
plan and an evening check-in by text message to its single user, the operator.</p>

<h2>What data is collected</h2>
<p>The mobile phone number of the single user, the text messages sent to that number,
replies sent back from it, and the routines, task history and plans the user enters.
No data is collected from anyone else, and there is no public sign-up.</p>

<h2>How it is used</h2>
<p>The phone number is used only to deliver the user's own reminders and to receive
their replies. Replies update the user's task list. Data is stored in the application's
private database and is not used for advertising.</p>

<h2>Sharing</h2>
<p>We do not sell or share your SMS opt-in data or personal information with third parties for marketing purposes.</p>
<p>Data is processed only by the service providers needed
to run the application: the text message provider that delivers messages and the
hosting provider that runs the application and its database.</p>

<h2>Opting out</h2>
<p>Reply STOP to any message to stop receiving texts. Reply HELP for help.</p>

<h2>Contact</h2>
<p>{contact}</p>
"""

_TERMS = """
<p>These terms cover Autopilot, a personal planning application operated by {brand}.</p>

<h2>The service</h2>
<p>Autopilot builds a daily plan of tasks, workouts and meals from rules the user sets,
and delivers it to the user. It is a planning tool. It is not medical, nutritional or
fitness advice, and it is provided as is, without warranty.</p>

<h2>SMS Terms</h2>
<p><strong>Program:</strong> Autopilot personal planning reminders from {brand}.</p>
<p><strong>What you receive:</strong> a morning daily plan, an evening check-in and
confirmations of replies you send.</p>
<p><strong>Message frequency:</strong> about 2 to 6 messages per day.</p>
<p><strong>Cost:</strong> message and data rates may apply.</p>
<p><strong>Opt out:</strong> reply STOP to any message to stop receiving texts. You can
reply START to resume.</p>
<p><strong>Help:</strong> reply HELP, or use the contact below.</p>
<p><strong>Consent:</strong> messages are sent only to the operator's own phone number,
with the operator's consent. Consent is not a condition of any purchase.</p>
<p>Mobile carriers are not liable for delayed or undelivered messages.</p>

<h2>Privacy</h2>
<p>See the <a href="/privacy">Privacy Policy</a>.</p>

<h2>Contact</h2>
<p>{contact}</p>
"""


def _render(title: str, body: str, brand: str, contact_email: str) -> str:
    brand = html.escape(brand)
    if contact_email:
        email = html.escape(contact_email)
        contact = f'Questions: <a href="mailto:{email}">{email}</a>'
    else:
        contact = "Questions: reply HELP to any message."
    return _PAGE.format(
        title=title, brand=brand, body=body.format(brand=brand, contact=contact)
    )


def privacy_page(brand: str, contact_email: str) -> str:
    return _render("Privacy Policy", _PRIVACY, brand, contact_email)


def terms_page(brand: str, contact_email: str) -> str:
    return _render("Terms &amp; Conditions", _TERMS, brand, contact_email)
