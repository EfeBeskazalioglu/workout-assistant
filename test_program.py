from datetime import date, timedelta

import pytest

from exercises import UnknownExerciseError
from progress import SetEntry
from program import Program, next_exercise, program_text, with_standard_names

TODAY = date(2026, 12, 29)


def make_program(**days):
    return Program.model_validate({"days": [
        {"name": name, "exercises": [{"exercise": e, "sets": 3, "reps": 8} for e in exercises]} for name, exercises in days.items()
    ]})


PROGRAM = make_program(A=["squat", "bench press"], B=["deadlift", "pull-up"])


def logged(*rows):
    return [SetEntry(workout_date=TODAY - timedelta(days=d), exercise=e) for d, e in rows]


@pytest.mark.parametrize("rows, day, exercise", [
    ([], "A", "squat"),                                            # nothing logged yet
    ([(0, "squat")], "A", "bench press"),
    ([(0, "bench")], "A", "squat"),                                # another order, old name
    ([(0, "squat"), (0, "bench press")], "A", None),               # day finished
    ([(2, "squat"), (2, "bench press")], "B", "deadlift"),
    ([(5, "squat"), (2, "deadlift")], "A", "squat"),               # after the last day comes the first
    ([(2, "squat"), (0, "squat")], "A", "bench press"),            # what is done today wins over the order
    ([(2, "squat"), (0, "leg press")], "B", "deadlift"),           # an extra exercise changes nothing
])
def test_next_exercise(rows, day, exercise):
    coming = next_exercise(PROGRAM, logged(*rows), TODAY)
    assert (coming.day, coming.exercise and coming.exercise.exercise) == (day, exercise)


def test_shared_exercise_follows_the_expected_day():
    program = make_program(A=["squat", "bench press"], B=["squat", "deadlift"])
    coming = next_exercise(program, logged((2, "squat"), (2, "bench press"), (0, "squat")), TODAY)
    assert (coming.day, coming.exercise.exercise) == ("B", "deadlift")


def test_following_day_wraps_around():
    assert next_exercise(PROGRAM, logged((0, "deadlift"), (0, "pull-up")), TODAY).following_day == "A"


def test_names_become_standard():
    program = with_standard_names(make_program(A=["bench", "barfiks"]), "A günü bench 3x8, barfiks 3x8")
    assert program_text(program) == "- A: bench press 3x8, pull-up 3x8"


@pytest.mark.parametrize("exercise", ["leg press", "squat", "zercher squat"])
def test_exercise_the_user_did_not_write_is_rejected(exercise):
    with pytest.raises(UnknownExerciseError):
        with_standard_names(make_program(A=["bench press", exercise]), "A günü bench press 3x8")
