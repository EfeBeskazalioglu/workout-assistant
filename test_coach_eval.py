"""The eval's own scoring, without the LLM."""
import re
from types import SimpleNamespace

import pytest

from eval.coach_cases import CASES, HISTORY
from eval.run_coach_eval import check
from exercises import match_exercise

CASE = dict(tools=[("get_progress", "squat")], saved=[], numbers=[95], must="düştü", must_not="yükseliyor")


def trial(tools=(("get_progress", "squat"),), saved=()):
    return SimpleNamespace(tools=list(tools), saved=list(saved))


def test_good_answer_passes_every_check():
    assert all(check(CASE, trial(), "95 kg, düştü.").values())


@pytest.mark.parametrize("failed, answer, kwargs", [
    ("tool", "95 düştü", {"tools": []}), ("saved", "95 düştü", {"saved": [("squat", 3, 5, 95)]}),
    ("numbers", "düştü", {}), ("content", "95", {}), ("no wrong claim", "95 düştü, yükseliyor", {}),
])
def test_each_mistake_fails_its_own_check(failed, answer, kwargs):
    assert [name for name, ok in check(CASE, trial(**kwargs), answer).items() if not ok] == [failed]


def test_cases_are_well_formed():
    assert len({c["id"] for c in CASES}) == len(CASES)
    for case in CASES:
        for pattern in (case.get("must"), case.get("must_not")):
            re.compile(pattern or "")
        for _, exercise in case.get("tools", []):
            assert exercise is None or match_exercise(exercise) == exercise
    assert all(match_exercise(row[1]) == row[1] for row in HISTORY)
