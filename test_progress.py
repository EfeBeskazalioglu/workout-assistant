from datetime import date, timedelta

import pytest

from progress import SetEntry, compare, epley_1rm, get_progress, missing_fields

DAY = date(2026, 12, 1)


def entry(day, weight, reps, exercise="bench press", sets=3, **extra):
    return SetEntry(workout_date=DAY + timedelta(days=day), exercise=exercise, sets=sets, reps=reps, weight=weight, **extra)


def progress(*rows, **kwargs):
    return get_progress([entry(*row) for row in rows], "bench press", **kwargs)


def test_epley():
    assert epley_1rm(100, 6) == pytest.approx(120)


def test_no_sessions():
    p = progress()
    assert (p.sessions, p.vs_previous, p.trend, p.missing_sessions, p.missing_days) == ([], None, None, 3, 14)


def test_first_session_has_no_comparison():
    p = progress((0, 100, 8))
    assert p.vs_previous is None and p.trend is None
    assert (p.missing_sessions, p.missing_days) == (2, 14)


def test_second_session_is_compared_but_has_no_trend():
    p = progress((0, 100, 8), (20, 102.5, 8))
    assert (p.vs_previous.direction, p.vs_previous.percent) == ("up", 2.5)
    assert p.trend is None
    assert (p.missing_sessions, p.missing_days) == (1, 0)


@pytest.mark.parametrize("last_day, has_trend, missing_days", [(13, False, 1), (14, True, 0)])
def test_trend_needs_14_days(last_day, has_trend, missing_days):
    p = progress((0, 100, 8), (7, 100, 8), (last_day, 105, 8))
    assert (p.trend is not None, p.missing_days) == (has_trend, missing_days)


@pytest.mark.parametrize("weights, direction", [
    ([100, 105, 110], "up"),
    ([100, 100, 101], "same"),
    ([100, 100, 80], "same"),      # one bad day is not a decline
    ([100, 90, 90], "down"),
])
def test_trend_direction(weights, direction):
    assert progress(*[(i * 7, w, 8) for i, w in enumerate(weights)]).trend.direction == direction


def test_one_day_is_one_session_with_its_best_set():
    p = progress((0, 80, 8), (0, 100, 5), (0, 90, 5))
    assert len(p.sessions) == 1
    assert p.sessions[0].top_set.weight_kg == 100
    assert p.sessions[0].volume_kg == 3 * (80 * 8 + 100 * 5 + 90 * 5)


@pytest.mark.parametrize("old, new, direction", [
    ((40, 15), (40, 18), "up"), ((40, 15), (45, 15), "up"), ((40, 15), (40, 15), "same"),
    ((40, 18), (40, 15), "down"), ((40, 20), (45, 15), "mixed"),
])
def test_high_reps_compare_weight_and_reps(old, new, direction):
    change = progress((0, *old), (7, *new)).vs_previous
    assert (change.basis, change.percent, change.direction) == ("weight_and_reps", None, direction)


def test_pounds_are_converted():
    p = get_progress([entry(0, 100, 8, unit="kg"), entry(7, 220.462, 8, unit="lb")], "bench press")
    assert p.vs_previous.direction == "same"


def test_bodyweight_exercise_compares_reps():
    p = get_progress([entry(0, None, 6, "pull-up"), entry(3, None, 8, "pull-up")], "pull-up")
    assert (p.vs_previous.direction, p.vs_previous.basis) == ("up", "weight_and_reps")


@pytest.mark.parametrize("row, missing", [
    (entry(0, None, 8), ["weight"]), (entry(0, 100, None), ["reps"]),
    (entry(0, None, None), ["reps", "weight"]), (entry(0, None, 8, "pull-up"), []),
    (entry(0, 100, 8, sets=None), []),
])
def test_missing_fields(row, missing):
    assert missing_fields(row) == missing


def test_incomplete_rows_are_left_out():
    assert len(progress((0, 100, 8), (7, None, 8), (9, 100, None)).sessions) == 1


def test_volume_is_unknown_without_sets():
    assert get_progress([entry(0, 100, 8, sets=None)], "bench press").sessions[0].volume_kg is None


def test_old_names_belong_to_the_same_history():
    p = get_progress([entry(0, 100, 8, "bench"), entry(7, 105, 8), entry(8, 60, 8, "squat")], "bench press")
    assert len(p.sessions) == 2


def test_since_limits_the_history():
    assert len(progress((0, 100, 8), (30, 105, 8), since=DAY + timedelta(days=10)).sessions) == 1


def test_compare_keeps_rpe():
    p = get_progress([entry(0, 100, 8, rpe=9), entry(7, 100, 8, rpe=7)], "bench press")
    assert (p.vs_previous.old.rpe, p.vs_previous.new.rpe) == (9, 7)
    assert compare(p.vs_previous.old, p.vs_previous.new).direction == "same"


def test_period_compares_its_first_and_last_session():
    p = progress((0, 80, 8), (30, 100, 8), (37, 105, 8), (50, 102.5, 8), since=DAY + timedelta(days=25))
    assert (p.period.old.weight_kg, p.period.new.weight_kg, p.period.percent) == (100, 102.5, 2.5)


def test_short_period_does_not_ask_for_data_the_history_has():
    p = progress((0, 80, 8), (30, 100, 8), (37, 105, 8), since=DAY + timedelta(days=25))
    assert p.trend is None and (p.missing_sessions, p.missing_days) == (0, 0)


def test_no_period_without_a_start_date_or_a_second_session():
    assert progress((0, 80, 8), (30, 100, 8)).period is None
    assert progress((0, 80, 8), (30, 100, 8), since=DAY + timedelta(days=25)).period is None
