"""The user's own training program and what comes next in it. Code decides, the LLM only reads the text."""
from datetime import date

from pydantic import BaseModel, Field, field_validator

from exercises import UnknownExerciseError, find_in_text, is_written, match_exercise, suggest
from progress import SetEntry


class ProgramExercise(BaseModel):
    exercise: str
    sets: int | None = None
    reps: str | None = None  # text, because "8-12" is common

    @field_validator("reps", mode="before")
    @classmethod
    def reps_as_text(cls, value):
        return str(value) if isinstance(value, int) else value


class ProgramDay(BaseModel):
    name: str
    exercises: list[ProgramExercise] = Field(min_length=1)


class Program(BaseModel):
    """Days in training order. After the last day the first one comes again."""
    days: list[ProgramDay] = Field(min_length=1)


class NextExercise(BaseModel):
    day: str
    exercise: ProgramExercise | None  # None: every exercise of the day is done
    following_day: str


def with_standard_names(program: Program, text: str) -> Program:
    """The program with standard names. Raises UnknownExerciseError for an exercise that is not
    on the list or that the user did not write: the LLM must not add its own."""
    in_text = find_in_text(text)
    days = []
    for day in program.days:
        exercises = {}
        for item in day.exercises:
            name = match_exercise(item.exercise)
            if name is None or not (name in in_text or is_written(item.exercise, text)):
                raise UnknownExerciseError(item.exercise, suggest(item.exercise))
            exercises.setdefault(name, item.model_copy(update={"exercise": name}))
        days.append(ProgramDay(name=day.name, exercises=list(exercises.values())))
    return Program(days=days)


def _best_day(program: Program, done: set[str], first: int = 0) -> int | None:
    """The day that shares the most exercises with done. On a tie, the first one counted from `first`."""
    order = [(first + i) % len(program.days) for i in range(len(program.days))]
    shared = {i: len(done & {e.exercise for e in program.days[i].exercises}) for i in order}
    best = max(order, key=lambda i: shared[i])
    return best if shared[best] else None


def next_exercise(program: Program, entries: list[SetEntry], today: date) -> NextExercise:
    """Today's day is the one that matches what was logged today. With nothing logged yet it is
    the day after the last trained one, so a missed day is not skipped, whatever its name says."""
    done_by_date: dict[date, set[str]] = {}
    for entry in entries:
        done_by_date.setdefault(entry.workout_date, set()).add(match_exercise(entry.exercise) or entry.exercise)

    expected = 0
    for day in sorted((d for d in done_by_date if d < today)):
        trained = _best_day(program, done_by_date[day], first=expected)
        if trained is not None:
            expected = (trained + 1) % len(program.days)

    done = done_by_date.get(today, set())
    index = _best_day(program, done, first=expected)
    if index is None:
        index = expected
    day = program.days[index]
    return NextExercise(
        day=day.name,
        exercise=next((e for e in day.exercises if e.exercise not in done), None),
        following_day=program.days[(index + 1) % len(program.days)].name,
    )


def exercise_text(item: ProgramExercise) -> str:
    amount = f"{item.sets}x{item.reps}" if item.sets and item.reps else f"{item.sets} set" if item.sets else item.reps or ""
    return f"{item.exercise} {amount}".strip()


def program_text(program: Program) -> str:
    return "\n".join(f"- {d.name}: {', '.join(map(exercise_text, d.exercises))}" for d in program.days)
