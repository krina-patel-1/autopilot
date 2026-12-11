from __future__ import annotations

from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

# Columns added after the first deploy: (table, column, SQL type).
# create_all only creates missing tables, so these are added by hand.
ADDED_COLUMNS = [
    ("routines", "time", "VARCHAR(5)"),
    ("daily_plans", "evening_sent_at", "TIMESTAMP WITH TIME ZONE"),
    ("routines", "pause_during_challenge", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("challenges", "reset_on_miss", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("daily_plans", "events", "JSON"),
    ("daily_plans", "health", "JSON"),
]


def upgrade(engine: Engine) -> None:
    Base.metadata.create_all(engine)
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, column, sql_type in ADDED_COLUMNS:
            existing = {col["name"] for col in inspector.get_columns(table)}
            if column not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))


def make_session_factory(database_url: str) -> sessionmaker[Session]:
    engine = create_engine(database_url, pool_pre_ping=True)
    upgrade(engine)
    return sessionmaker(engine, expire_on_commit=False)
