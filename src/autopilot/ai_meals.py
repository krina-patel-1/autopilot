"""Let Claude arrange the day's meals, inside the rules.

Claude only chooses from the meal library. Its answer is checked by the same
validator as the built-in planner, and anything that fails (or any API problem)
falls back to the built-in plan. Only the meal library and diet targets are sent.
"""

from __future__ import annotations

import json
import logging
from datetime import date

import anthropic

from .meals import DietRules, Meal, validate_day

log = logging.getLogger(__name__)

SYSTEM = (
    "You arrange one day of meals for a home meal planner. Choose only from the meal "
    "library you are given, using each meal's exact name. Meet the protein floor and "
    "stay inside the calorie range. Prefer meals that were not eaten in the last few "
    "days, and use as few snacks as the targets allow."
)


def _schema(names: dict[str, list[str]]) -> dict:
    return {
        "type": "object",
        "properties": {
            "breakfast": {"type": "string", "enum": names["breakfast"]},
            "lunch": {"type": "string", "enum": names["lunch"]},
            "dinner": {"type": "string", "enum": names["dinner"]},
            "snacks": {"type": "array", "items": {"type": "string", "enum": names["snack"]}},
        },
        "required": ["breakfast", "lunch", "dinner", "snacks"],
        "additionalProperties": False,
    }


def arrange(
    library: list[Meal],
    rules: DietRules,
    day: date,
    baseline: list[Meal],
    recent: list[str],
    api_key: str,
    model: str,
    client: anthropic.Anthropic | None = None,
) -> list[Meal] | None:
    """Claude's validated plan for the day, or None to use the built-in plan.

    Monday to Friday the breakfast and lunch stay as the built-in plan has them,
    because those are the meals prepped on Sunday.
    """
    allowed = [meal for meal in library if rules.allows(meal)]
    by_name = {meal.name: meal for meal in allowed}
    names = {
        slot: sorted(meal.name for meal in allowed if meal.slot == slot)
        for slot in ("breakfast", "lunch", "dinner", "snack")
    }
    if not all(names.values()):
        return None
    prepped = day.isoweekday() <= 5
    request = {
        "weekday": day.strftime("%A"),
        "protein_floor_g": rules.protein_floor_g,
        "calorie_target": rules.calorie_target,
        "calorie_range": rules.calorie_range(),
        "max_snacks": 3,
        "fixed": (
            {"breakfast": baseline[0].name, "lunch": baseline[1].name} if prepped else {}
        ),
        "eaten_recently": recent,
        "library": [
            {"name": m.name, "slot": m.slot, "protein_g": m.protein_g, "calories": m.calories}
            for m in allowed
        ],
    }
    try:
        client = client or anthropic.Anthropic(api_key=api_key, timeout=30.0, max_retries=1)
        response = client.messages.create(
            model=model,
            max_tokens=4000,
            system=SYSTEM,
            output_config={
                "effort": "low",
                "format": {"type": "json_schema", "schema": _schema(names)},
            },
            messages=[{"role": "user", "content": json.dumps(request)}],
        )
        if response.stop_reason != "end_turn":
            log.warning("Claude meal plan not used: stopped with %s", response.stop_reason)
            return None
        choice = json.loads(next(b.text for b in response.content if b.type == "text"))
        plan = [
            by_name[choice["breakfast"]],
            by_name[choice["lunch"]],
            by_name[choice["dinner"]],
            *(by_name[name] for name in choice["snacks"]),
        ]
    except anthropic.APIError as exc:
        log.warning("Claude meal plan not used: %s", type(exc).__name__)
        return None
    except (KeyError, ValueError, StopIteration, TypeError) as exc:
        log.warning("Claude meal plan not used: bad answer (%s)", type(exc).__name__)
        return None
    problems = validate_day(plan, rules, library)
    if prepped and [m.name for m in plan[:2]] != [m.name for m in baseline[:2]]:
        problems.append("changed the prepped breakfast or lunch")
    if problems:
        log.warning("Claude meal plan rejected by the validator: %s", "; ".join(problems))
        return None
    return plan
