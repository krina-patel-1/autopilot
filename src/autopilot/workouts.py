"""The day's workout, read from the weekly program in workouts.yaml."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml

from .recurrence import WEEKDAYS


class WorkoutError(ValueError):
    pass


def load_program(path: str | Path) -> dict:
    """Read and check the program. Raises WorkoutError on a malformed file."""
    data = yaml.safe_load(Path(path).read_text()) or {}
    week = data.get("week") or {}
    if not isinstance(week, dict):
        raise WorkoutError("workouts.yaml: 'week' must map weekdays to workouts")
    for key, entry in week.items():
        if key not in WEEKDAYS:
            raise WorkoutError(f"workouts.yaml: unknown weekday '{key}'")
        if not isinstance(entry, dict) or not str(entry.get("name") or "").strip():
            raise WorkoutError(f"workouts.yaml: {key} needs a name")
        exercises = entry.get("exercises") or []
        if not isinstance(exercises, list) or not exercises:
            raise WorkoutError(f"workouts.yaml: {key} needs a list of exercises")
    targets = data.get("targets") or []
    if not isinstance(targets, list):
        raise WorkoutError("workouts.yaml: 'targets' must be a list")
    progression = data.get("progression") or {}
    if not isinstance(progression, dict):
        raise WorkoutError("workouts.yaml: 'progression' must be a set of options")
    for key in ("increase", "long_break_days"):
        value = progression.get(key, 1)
        if not isinstance(value, int | float) or isinstance(value, bool) or value <= 0:
            raise WorkoutError(f"workouts.yaml: progression {key} must be a positive number")
    return {
        "week": week,
        "targets": [str(t) for t in targets],
        "progression": progression,
        "paused": bool(data.get("paused")),
        "pause_note": str(data.get("pause_note") or "").strip(),
    }


def workout_for(program: dict, day: date) -> dict | None:
    """The workout for this date, or None when the program has nothing that day."""
    entry = program["week"].get(WEEKDAYS[day.weekday()])
    if entry is None:
        return None
    if program.get("paused"):
        note = program.get("pause_note") or "training is paused"
        return {"summary": f"Paused ({note})", "name": "paused", "exercises": [],
                "targets": [], "note": note}
    exercises = [str(item) for item in entry["exercises"]]
    name = str(entry["name"]).strip()
    return {
        "summary": f"{name} ({len(exercises)} exercises)",
        "name": name,
        "exercises": exercises,
        "targets": program["targets"],
    }
