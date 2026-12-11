"""Database tables. Every table carries a user_id."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# task_instances.status values
PENDING = "pending"   # open; overdue once its due_date has passed
DONE = "done"
SKIPPED = "skipped"   # you chose to skip it
MISSED = "missed"     # never done, and a newer occurrence has replaced it


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(255))
    timezone: Mapped[str] = mapped_column(String(64))
    morning_time: Mapped[str] = mapped_column(String(5))  # "HH:MM"
    evening_time: Mapped[str] = mapped_column(String(5))


class Routine(Base):
    __tablename__ = "routines"
    __table_args__ = (UniqueConstraint("user_id", "title"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    repeat_rule: Mapped[dict] = mapped_column(JSON)
    start_date: Mapped[date] = mapped_column(Date)  # no occurrences before this
    time: Mapped[str | None] = mapped_column(String(5))  # "HH:MM", or None for all day
    # Not due while a challenge is running, because a checklist item covers it.
    pause_during_challenge: Mapped[bool] = mapped_column(default=False, server_default=false())
    active: Mapped[bool] = mapped_column(default=True)

    instances: Mapped[list[TaskInstance]] = relationship(back_populates="routine")


class TaskInstance(Base):
    __tablename__ = "task_instances"
    __table_args__ = (UniqueConstraint("routine_id", "due_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    routine_id: Mapped[int] = mapped_column(ForeignKey("routines.id"), index=True)
    due_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(16), default=PENDING)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    routine: Mapped[Routine] = relationship(back_populates="instances")


class DailyPlan(Base):
    __tablename__ = "daily_plans"
    __table_args__ = (UniqueConstraint("user_id", "date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    tasks: Mapped[list] = mapped_column(JSON)
    workout: Mapped[dict | None] = mapped_column(JSON)
    meals: Mapped[dict | None] = mapped_column(JSON)
    events: Mapped[list | None] = mapped_column(JSON)   # calendar appointments
    health: Mapped[dict | None] = mapped_column(JSON)   # Oura scores
    validated: Mapped[bool] = mapped_column(default=False)
    message: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evening_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Challenge(Base):
    __tablename__ = "challenges"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    items: Mapped[list] = mapped_column(JSON)  # [{"key": ..., "label": ...}]
    days: Mapped[int] = mapped_column()
    start_date: Mapped[date] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(default=True)
    # True: a missed day sends the count back to day 1. False: days just count up.
    reset_on_miss: Mapped[bool] = mapped_column(default=True, server_default=true())


class ChallengeLog(Base):
    __tablename__ = "challenge_logs"
    __table_args__ = (UniqueConstraint("challenge_id", "date", "item"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    challenge_id: Mapped[int] = mapped_column(ForeignKey("challenges.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    item: Mapped[str] = mapped_column(String(100))
    done: Mapped[bool] = mapped_column(default=False)


class OuraToken(Base):
    """OAuth tokens for the user's Oura account. Never shown or logged."""

    __tablename__ = "oura_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    access_token: Mapped[str] = mapped_column(Text)
    refresh_token: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LiftLog(Base):
    """What was lifted: one row per exercise per day."""

    __tablename__ = "lift_logs"
    __table_args__ = (UniqueConstraint("user_id", "date", "exercise"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    exercise: Mapped[str] = mapped_column(String(120))
    weight: Mapped[float] = mapped_column()
    reps: Mapped[int] = mapped_column()
