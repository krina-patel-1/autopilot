"""Meal planner: builds a day of meals from the meal library, inside the diet rules.

The planner only picks from meals.yaml, and every plan is checked by `validate_day`
before it is used. The same validator will check plans arranged by an AI model.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

SLOTS = ("breakfast", "lunch", "dinner", "snack")
MAX_SNACKS = 3
CALORIE_TOLERANCE = 0.10  # a plan may be within 10% of the calorie target

# What each diet rule forbids, by the ingredient groups a meal lists in `contains`.
DIET_RULES = {
    "vegetarian": {"meat", "fish"},
    "no eggs": {"egg"},
    "no dairy": {"dairy"},
    "vegan": {"meat", "fish", "egg", "dairy"},
    "no soy": {"soy"},
    "no gluten": {"gluten"},
    "no nuts": {"nuts"},
}


class MealError(ValueError):
    pass


@dataclass(frozen=True)
class Meal:
    name: str
    slot: str
    protein_g: int
    calories: int
    contains: frozenset[str]

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "slot": self.slot,
            "protein_g": self.protein_g,
            "calories": self.calories,
        }


@dataclass(frozen=True)
class DietRules:
    forbidden: frozenset[str]
    protein_floor_g: int
    calorie_target: int | None

    @classmethod
    def from_config(cls, diet: dict | None) -> DietRules:
        diet = diet or {}
        forbidden: set[str] = set()
        for rule in diet.get("rules") or []:
            key = str(rule).strip().lower()
            if key not in DIET_RULES:
                raise MealError(f"unknown diet rule {rule!r}; known: {sorted(DIET_RULES)}")
            forbidden |= DIET_RULES[key]
        floor = diet.get("protein_floor_g", 0)
        target = diet.get("calorie_target")
        for label, value in (("protein_floor_g", floor), ("calorie_target", target)):
            if value is not None and (not isinstance(value, int) or value < 0):
                raise MealError(f"diet.{label} must be a whole number, got {value!r}")
        return cls(frozenset(forbidden), floor, target)

    def calorie_range(self) -> list[int] | None:
        if not self.calorie_target:
            return None
        spread = self.calorie_target * CALORIE_TOLERANCE
        return [round(self.calorie_target - spread), round(self.calorie_target + spread)]

    def allows(self, meal: Meal) -> bool:
        return not (meal.contains & self.forbidden)


def load_meals(path: str | Path) -> list[Meal]:
    with open(path) as f:
        raw = (yaml.safe_load(f) or {}).get("meals") or []
    meals, seen = [], set()
    for item in raw:
        name = str(item.get("name", "")).strip()
        if not name or name.lower() in seen:
            raise MealError(f"every meal needs a different name, got {name!r}")
        seen.add(name.lower())
        if item.get("slot") not in SLOTS:
            raise MealError(f"{name}: slot must be one of {SLOTS}")
        for field in ("protein_g", "calories"):
            if not isinstance(item.get(field), int) or item[field] < 0:
                raise MealError(f"{name}: {field} must be a whole number")
        meals.append(
            Meal(
                name=name,
                slot=item["slot"],
                protein_g=item["protein_g"],
                calories=item["calories"],
                contains=frozenset(str(c).lower() for c in item.get("contains") or []),
            )
        )
    return meals


def validate_day(day_meals: list[Meal], rules: DietRules, library: list[Meal]) -> list[str]:
    """Every reason this day of meals breaks the rules. An empty list means it passes."""
    problems = []
    known = {meal.name for meal in library}
    for meal in day_meals:
        if meal.name not in known:
            problems.append(f"{meal.name} is not in the meal library")
        broken = meal.contains & rules.forbidden
        if broken:
            problems.append(f"{meal.name} contains {', '.join(sorted(broken))}")
    for slot in ("breakfast", "lunch", "dinner"):
        if sum(meal.slot == slot for meal in day_meals) != 1:
            problems.append(f"needs exactly one {slot}")
    if sum(meal.slot == "snack" for meal in day_meals) > MAX_SNACKS:
        problems.append(f"more than {MAX_SNACKS} snacks")
    protein = sum(meal.protein_g for meal in day_meals)
    if protein < rules.protein_floor_g:
        problems.append(f"{protein} g protein is under the {rules.protein_floor_g} g floor")
    if rules.calorie_target:
        calories = sum(meal.calories for meal in day_meals)
        if abs(calories - rules.calorie_target) > rules.calorie_target * CALORIE_TOLERANCE:
            problems.append(
                f"{calories} kcal is more than {CALORIE_TOLERANCE:.0%} "
                f"from the {rules.calorie_target} kcal target"
            )
    return problems


def build_day(library: list[Meal], rules: DietRules, day: date) -> list[Meal]:
    """Pick a valid day of meals. The same date always gives the same plan.

    Monday to Friday share one breakfast and one lunch per week, to match a Sunday
    meal prep; dinner and snacks change daily. Raises MealError if the library
    cannot satisfy the rules.
    """
    allowed = [meal for meal in library if rules.allows(meal)]
    year, week, weekday = day.isocalendar()
    weekly = random.Random(year * 100 + week)
    daily = random.Random(day.toordinal())

    def pick(slot: str, rng: random.Random) -> list[Meal]:
        options = sorted((m for m in allowed if m.slot == slot), key=lambda m: m.name)
        rng.shuffle(options)
        return options

    prep = weekly if weekday <= 5 else daily
    breakfasts, lunches = pick("breakfast", prep), pick("lunch", prep)
    dinners, snacks = pick("dinner", daily), pick("snack", daily)
    snack_sets = [
        list(combo)
        for size in range(MAX_SNACKS + 1)
        for combo in itertools.combinations(snacks, size)
    ]

    def best(breakfast_options: list[Meal], lunch_options: list[Meal]) -> list[Meal] | None:
        winner, winner_score = None, None
        for b, lunch, d, extra in itertools.product(
            breakfast_options, lunch_options, dinners, snack_sets
        ):
            candidate = [b, lunch, d, *extra]
            if validate_day(candidate, rules, library):
                continue
            calories = sum(meal.calories for meal in candidate)
            # Take the day's first dinner in rotation that works, with the fewest
            # snacks; among those, the one closest to the calorie target. The
            # validator has already kept every candidate inside the calorie range.
            off_target = abs(calories - rules.calorie_target) if rules.calorie_target else 0
            score = (dinners.index(d), len(extra), off_target)
            if winner_score is None or score < winner_score:
                winner, winner_score = candidate, score
        return winner

    # First try to keep the week's prepped breakfast and lunch, then anything valid.
    plan = best(breakfasts[:1], lunches[:1]) or best(breakfasts, lunches)
    if plan is None:
        raise MealError(
            "no combination of meals in the library meets the diet rules; "
            "add higher-protein meals or adjust the targets"
        )
    return plan


def summarize(day_meals: list[Meal]) -> dict:
    protein = sum(meal.protein_g for meal in day_meals)
    calories = sum(meal.calories for meal in day_meals)
    return {
        "summary": f"{protein} g protein planned",
        "protein_g": protein,
        "calories": calories,
        "items": [meal.as_dict() for meal in day_meals],
    }
