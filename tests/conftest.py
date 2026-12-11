import re
import tempfile
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from autopilot.models import Base, User
from autopilot.settings import Settings


@pytest.fixture
def sessions():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def user(sessions):
    with sessions() as s:
        u = User(timezone="America/New_York", morning_time="07:00", evening_time="20:00")
        s.add(u)
        s.commit()
        return u


@pytest.fixture
def settings():
    return Settings(
        database_url="sqlite://", base_url="https://example.test", plan_token="tok123",
        delivery="console", email_to="", email_from="", smtp_host="", smtp_port=587,
        smtp_user="", smtp_password="", config_path="config.yaml", meals_path="no-meals.yaml",
        workouts_path="no-workouts.yaml",
    )


class FakeSender:
    def __init__(self, fail_first=False):
        self.sent = []
        self.fail_first = fail_first

    def send(self, subject, body):
        if self.fail_first:
            self.fail_first = False
            raise ConnectionError("smtp down")
        self.sent.append((subject, body))


@pytest.fixture
def sender():
    return FakeSender()


FRI = date(2026, 12, 11)
SAT = date(2026, 12, 12)


def active_workouts() -> Path:
    """A copy of the repo's workouts.yaml with training switched on, whatever the repo says."""
    source = Path(__file__).resolve().parent.parent / "workouts.yaml"
    text = re.sub(r"(?m)^paused:.*$", "paused: false", source.read_text())
    copy = Path(tempfile.mkdtemp()) / "workouts.yaml"
    copy.write_text(text)
    return copy
