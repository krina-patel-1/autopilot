import dataclasses
import io
import json
import urllib.error

import pytest

from autopilot.delivery import ConsoleSender, MultiSender, ResendSender, make_sender


def test_console_is_default(settings):
    assert isinstance(make_sender(settings), ConsoleSender)


def test_resend_needs_its_settings(settings):
    with pytest.raises(RuntimeError, match="RESEND_API_KEY"):
        make_sender(dataclasses.replace(settings, delivery="resend"))


@pytest.fixture
def resend(settings):
    return make_sender(dataclasses.replace(
        settings, delivery="resend", resend_api_key="re_test",
        email_to="me@example.test", email_from="Autopilot <onboarding@resend.dev>",
    ))


def test_resend_posts_the_message(resend, monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        seen["body"] = json.loads(request.data)
        return io.BytesIO(b'{"id": "1"}')

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert isinstance(resend, ResendSender)
    resend.send("Plan", "Good morning.")
    assert seen["url"] == "https://api.resend.com/emails"
    assert seen["auth"] == "Bearer re_test"
    assert seen["body"] == {
        "from": "Autopilot <onboarding@resend.dev>", "to": ["me@example.test"],
        "subject": "Plan", "text": "Good morning.",
    }


def test_resend_error_is_readable_and_hides_the_key(resend, monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"message": "bad sender"}'))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(RuntimeError) as err:
        resend.send("Plan", "Good morning.")
    assert "403" in str(err.value) and "bad sender" in str(err.value)
    assert "re_test" not in str(err.value)


@pytest.fixture
def whatsapp_settings(settings):
    return dataclasses.replace(
        settings, delivery="whatsapp", twilio_account_sid="AC123", twilio_auth_token="tok",
        twilio_from="+1 415 523 8886", twilio_to="whatsapp:+15550001111",
    )


def test_whatsapp_posts_to_twilio(whatsapp_settings, monkeypatch):
    import base64
    import urllib.parse
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        seen["form"] = dict(urllib.parse.parse_qsl(request.data.decode()))
        return io.BytesIO(b"{}")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    make_sender(whatsapp_settings).send("Plan", "Good morning.")
    assert seen["url"] == "https://api.twilio.com/2010-04-01/Accounts/AC123/Messages.json"
    assert seen["auth"] == "Basic " + base64.b64encode(b"AC123:tok").decode()
    assert seen["form"] == {
        "From": "whatsapp:+14155238886", "To": "whatsapp:+15550001111", "Body": "Good morning.",
    }


def test_whatsapp_error_hides_the_token(whatsapp_settings, monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 400, "Bad", {}, io.BytesIO(b'{"message": "not joined"}'))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(RuntimeError) as err:
        make_sender(whatsapp_settings).send("Plan", "x")
    assert "not joined" in str(err.value) and "tok" not in str(err.value)


def test_several_channels_survive_one_failing(whatsapp_settings, monkeypatch, capsys):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 500, "Down", {}, io.BytesIO(b"down"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    both = make_sender(dataclasses.replace(whatsapp_settings, delivery="whatsapp, console"))
    assert isinstance(both, MultiSender)
    both.send("Plan", "Good morning.")  # console still delivers, so no error
    assert "Good morning." in capsys.readouterr().out

    only = make_sender(whatsapp_settings)
    with pytest.raises(RuntimeError):
        only.send("Plan", "Good morning.")


def test_unknown_channel_is_rejected(settings):
    with pytest.raises(RuntimeError, match="unknown DELIVERY"):
        make_sender(dataclasses.replace(settings, delivery="whatsapp,pigeon"))
