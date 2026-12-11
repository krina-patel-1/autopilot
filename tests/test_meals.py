import dataclasses
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autopilot.jobs import run_morning
from autopilot.main import create_app
from autopilot.meals import (
    DietRules,
    Meal,
    MealError,
    build_day,
    load_meals,
    summarize,
    validate_day,
)

REPO = Path(__file__).parent.parent
LIBRARY = load_meals(REPO / "meals.yaml")
RULES = DietRules.from_config(
    {"rules": ["vegetarian", "no eggs"], "protein_floor_g": 140, "calorie_target": None}
)
MONDAY = date(2026, 12, 14)


def test_every_plan_for_a_year_meets_the_rules():
    """The spec's 'done when': vegetarian, no eggs, at least 140 g protein."""
    for n in range(365):
        plan = build_day(LIBRARY, RULES, MONDAY + timedelta(days=n))
        assert validate_day(plan, RULES, LIBRARY) == []
        assert sum(m.protein_g for m in plan) >= 140
        assert not any(m.contains & {"meat", "fish", "egg"} for m in plan)


def test_weekday_breakfast_and_lunch_match_the_sunday_meal_prep():
    week = [build_day(LIBRARY, RULES, MONDAY + timedelta(days=n)) for n in range(5)]
    assert len({plan[0].name for plan in week}) == 1
    assert len({plan[1].name for plan in week}) == 1
    assert len({plan[2].name for plan in week}) > 1  # dinners vary


def test_same_day_gives_the_same_plan():
    assert build_day(LIBRARY, RULES, MONDAY) == build_day(LIBRARY, RULES, MONDAY)


def test_calorie_target_is_respected():
    rules = dataclasses.replace(RULES, calorie_target=1900)
    for n in range(30):
        plan = build_day(LIBRARY, rules, MONDAY + timedelta(days=n))
        assert abs(sum(m.calories for m in plan) - 1900) <= 190
        assert sum(m.protein_g for m in plan) >= 140


def test_validator_rejects_bad_plans():
    egg = Meal("Omelette", "breakfast", 30, 300, frozenset({"egg"}))
    plan = build_day(LIBRARY, RULES, MONDAY)
    assert any("egg" in p for p in validate_day([egg, *plan[1:]], RULES, [*LIBRARY, egg]))
    assert any("not in the meal library" in p for p in validate_day([egg, *plan[1:]], RULES,
                                                                     LIBRARY))
    light = [m for m in plan if m.slot != "snack"]
    if sum(m.protein_g for m in light) < 140:
        assert any("under the 140 g floor" in p for p in validate_day(light, RULES, LIBRARY))
    assert any("exactly one dinner" in p for p in validate_day(plan[:2], RULES, LIBRARY))


def test_diet_rules_filter_the_library():
    vegan = DietRules.from_config({"rules": ["vegan"], "protein_floor_g": 100})
    assert not any("dairy" in m.contains for m in build_day(LIBRARY, vegan, MONDAY))
    with pytest.raises(MealError, match="unknown diet rule"):
        DietRules.from_config({"rules": ["carnivore"]})


def test_impossible_rules_raise():
    with pytest.raises(MealError, match="no combination"):
        build_day(LIBRARY, dataclasses.replace(RULES, protein_floor_g=400), MONDAY)


def test_meals_in_the_message_and_on_the_page(sessions, user, settings, sender):
    with_meals = dataclasses.replace(
        settings, meals_path=str(REPO / "meals.yaml"), config_path=str(REPO / "config.yaml")
    )
    run_morning(sessions, sender, with_meals, today=MONDAY)
    import yaml
    rules = DietRules.from_config(yaml.safe_load((REPO / "config.yaml").read_text())["diet"])
    expected = summarize(build_day(LIBRARY, rules, MONDAY))
    assert f"Meals: {expected['protein_g']} g protein planned" in sender.sent[0][1]
    page = TestClient(create_app(with_meals, sessions, run_scheduler=False)).get(
        "/plan/tok123/2026-12-14").text
    assert expected["items"][0]["name"] in page and "Macros are estimates" in page


def test_missing_meal_library_does_not_block_the_plan(sessions, user, settings, sender):
    assert run_morning(sessions, sender, settings, today=MONDAY) is True
    assert "Meals:" not in sender.sent[0][1]


def test_repo_config_and_library_work_together_all_year():
    """Your real settings: every day valid, and the weekday meal prep always holds."""
    import yaml
    rules = DietRules.from_config(yaml.safe_load((REPO / "config.yaml").read_text())["diet"])
    assert rules.calorie_target and rules.protein_floor_g >= 100
    for week in range(52):
        days = [build_day(LIBRARY, rules, MONDAY + timedelta(days=7 * week + n)) for n in range(7)]
        for plan in days:
            assert validate_day(plan, rules, LIBRARY) == []
        assert len({plan[0].name for plan in days[:5]}) == 1
        assert len({plan[1].name for plan in days[:5]}) == 1
