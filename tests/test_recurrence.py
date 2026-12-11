from datetime import date

import pytest

from autopilot.recurrence import InvalidRule, due_dates, is_due, validate_rule


def test_daily():
    assert is_due({"type": "daily"}, date(2026, 12, 10))


def test_weekly_only_on_its_day():
    rule = validate_rule({"type": "weekly", "weekday": "Friday"})
    assert rule == {"type": "weekly", "weekdays": ["fri"]}
    assert is_due(rule, date(2026, 12, 11))       # a Friday
    assert not is_due(rule, date(2026, 12, 12))


def test_monthly_clamps_to_month_end():
    rule = validate_rule({"type": "monthly", "day": 31})
    assert is_due(rule, date(2026, 1, 31))
    assert is_due(rule, date(2026, 2, 28))
    assert is_due(rule, date(2028, 2, 29))
    assert is_due(rule, date(2026, 4, 30))
    assert not is_due(rule, date(2026, 1, 30))


def test_yearly_and_leap_day():
    rule = validate_rule({"type": "yearly", "month": 4, "day": 15})
    assert is_due(rule, date(2027, 4, 15))
    assert not is_due(rule, date(2027, 5, 15))
    leap = validate_rule({"type": "yearly", "month": 2, "day": 29})
    assert is_due(leap, date(2028, 2, 29))
    assert not is_due(leap, date(2028, 2, 28))
    assert is_due(leap, date(2027, 2, 28))


def test_every_n_days_counts_from_anchor():
    rule = validate_rule({"type": "every_n_days", "n": 3, "anchor": "2026-12-01"})
    assert list(due_dates(rule, date(2026, 11, 25), date(2026, 12, 8))) == [
        date(2026, 12, 1), date(2026, 12, 4), date(2026, 12, 7),
    ]


@pytest.mark.parametrize("rule", [
    None,
    {"type": "fortnightly"},
    {"type": "weekly", "weekday": "someday"},
    {"type": "monthly", "day": 0},
    {"type": "monthly", "day": 32},
    {"type": "yearly", "month": 2, "day": 30},
    {"type": "yearly", "month": 13, "day": 1},
    {"type": "every_n_days", "n": 0, "anchor": "2026-01-01"},
    {"type": "every_n_days", "n": 2, "anchor": "soon"},
    {"type": "every_n_days", "n": 2},
])
def test_bad_rules_rejected(rule):
    with pytest.raises(InvalidRule):
        validate_rule(rule)


def test_weekly_on_several_days():
    rule = validate_rule({"type": "weekly", "weekdays": ["Fri", "mon", "tue", "thu"]})
    assert rule["weekdays"] == ["mon", "tue", "thu", "fri"]
    due = [d.strftime("%a") for d in due_dates(rule, date(2026, 12, 7), date(2026, 12, 13))]
    assert due == ["Mon", "Tue", "Thu", "Fri"]


def test_old_single_weekday_rows_still_work():
    assert is_due({"type": "weekly", "weekday": "fri"}, date(2026, 12, 11))


def test_weekly_rejects_empty_or_unknown_days():
    for bad in ([], ["mon", "funday"]):
        with pytest.raises(InvalidRule):
            validate_rule({"type": "weekly", "weekdays": bad})
