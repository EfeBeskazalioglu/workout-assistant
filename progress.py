"""Progress numbers, computed only by code. The coach may explain them but never makes its own."""
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel

from exercises import BODYWEIGHT, match_exercise

KG_PER_LB = 0.45359237
MAX_REPS_FOR_1RM = 12       # Epley is unreliable above this
MIN_TREND_SESSIONS = 3
MIN_TREND_DAYS = 14
TREND_THRESHOLD = 2.5       # percent; a smaller change counts as "same"

Direction = Literal["up", "same", "down", "mixed"]


class SetEntry(BaseModel):
    """One saved row of one exercise."""
    workout_date: date
    exercise: str
    sets: int | None = None
    reps: int | None = None
    weight: float | None = None
    unit: str | None = None
    rpe: float | None = None


class TopSet(BaseModel):
    """The best set of a session. weight_kg 0 means body weight."""
    workout_date: date
    weight_kg: float
    reps: int
    rpe: float | None
    e1rm_kg: float | None


class Session(BaseModel):
    workout_date: date
    top_set: TopSet
    volume_kg: float | None  # None when a number is missing


class Change(BaseModel):
    """old -> new. percent is only set when estimated 1RMs were compared;
    "mixed" means more weight with fewer reps or the reverse, where 1RM can't be used."""
    direction: Direction
    basis: Literal["e1rm", "weight_and_reps"]
    percent: float | None
    old: TopSet
    new: TopSet


class Progress(BaseModel):
    exercise: str
    sessions: list[Session]
    vs_previous: Change | None
    trend: Change | None
    # Only for a question about a period ("the last month"): its first session -> its last one
    since: date | None = None
    period: Change | None = None
    # What the whole history still needs before a trend can be given
    missing_sessions: int
    missing_days: int


def epley_1rm(weight: float, reps: int) -> float:
    return weight * (1 + reps / 30)


def missing_fields(entry: SetEntry) -> list[str]:
    """What the user has to add before this entry can be compared."""
    missing = [] if entry.reps else ["reps"]
    if entry.weight is None and entry.exercise not in BODYWEIGHT:
        missing.append("weight")
    return missing


def _weight_kg(entry: SetEntry) -> float:
    weight = entry.weight or 0.0
    return weight * KG_PER_LB if entry.unit == "lb" else weight


def _top_set(entry: SetEntry) -> TopSet:
    weight = _weight_kg(entry)
    usable = weight > 0 and entry.reps <= MAX_REPS_FOR_1RM
    return TopSet(
        workout_date=entry.workout_date, weight_kg=round(weight, 1), reps=entry.reps, rpe=entry.rpe,
        e1rm_kg=round(epley_1rm(weight, entry.reps), 1) if usable else None,
    )


def _best(sets: list[TopSet]) -> TopSet:
    """Highest estimated 1RM; without one for every set, the heaviest and then most reps."""
    if all(s.e1rm_kg for s in sets):
        return max(sets, key=lambda s: s.e1rm_kg)
    return max(sets, key=lambda s: (s.weight_kg, s.reps))


def _volume(entries: list[SetEntry]) -> float | None:
    if any(not (e.sets and e.reps and e.weight) for e in entries):
        return None
    return round(sum(e.sets * e.reps * _weight_kg(e) for e in entries), 1)


def build_sessions(entries: list[SetEntry]) -> list[Session]:
    """One session per day, oldest first. Entries that can't be compared are left out."""
    by_day: dict[date, list[SetEntry]] = {}
    for entry in entries:
        if not missing_fields(entry):
            by_day.setdefault(entry.workout_date, []).append(entry)
    return [
        Session(workout_date=day, top_set=_best([_top_set(e) for e in rows]), volume_kg=_volume(rows))
        for day, rows in sorted(by_day.items())
    ]


def compare(old: TopSet, new: TopSet, threshold: float = 0.0) -> Change:
    """threshold: percent change of the estimated 1RM that still counts as the same."""
    if old.e1rm_kg and new.e1rm_kg:
        # From the weights, not from the already rounded 1RMs
        ratio = epley_1rm(new.weight_kg, new.reps) / epley_1rm(old.weight_kg, old.reps)
        percent = round((ratio - 1) * 100, 1)
        direction = "same" if abs(percent) <= threshold else "up" if percent > 0 else "down"
        return Change(direction=direction, basis="e1rm", percent=percent, old=old, new=new)

    weight, reps = new.weight_kg - old.weight_kg, new.reps - old.reps
    if weight == 0 and reps == 0:
        direction = "same"
    elif weight >= 0 and reps >= 0:
        direction = "up"
    elif weight <= 0 and reps <= 0:
        direction = "down"
    else:
        direction = "mixed"
    return Change(direction=direction, basis="weight_and_reps", percent=None, old=old, new=new)


def _trend(sessions: list[Session]) -> Change:
    """Best of the last two sessions against the best before them.
    Two sessions, so that one bad day is not called a decline."""
    tops = [s.top_set for s in sessions]
    return compare(_best(tops[:-2]), _best(tops[-2:]), threshold=TREND_THRESHOLD)


def _missing_for_trend(sessions: list[Session]) -> tuple[int, int]:
    """Sessions and days that are still missing."""
    span = (sessions[-1].workout_date - sessions[0].workout_date) if sessions else timedelta(0)
    return max(0, MIN_TREND_SESSIONS - len(sessions)), max(0, MIN_TREND_DAYS - span.days)


def get_progress(entries: list[SetEntry], exercise: str, since: date | None = None) -> Progress:
    """Progress of one exercise, given by its standard name. Older rows were saved
    before the exercise list existed, so stored names are matched here too."""
    history = build_sessions([
        e.model_copy(update={"exercise": exercise})
        for e in entries
        if (match_exercise(e.exercise) or e.exercise) == exercise
    ])
    sessions = [s for s in history if since is None or s.workout_date >= since]
    missing_sessions, missing_days = _missing_for_trend(history)
    return Progress(
        exercise=exercise,
        sessions=sessions,
        vs_previous=compare(sessions[-2].top_set, sessions[-1].top_set) if len(sessions) >= 2 else None,
        trend=_trend(sessions) if _missing_for_trend(sessions) == (0, 0) else None,
        since=since,
        period=compare(sessions[0].top_set, sessions[-1].top_set) if since and len(sessions) >= 2 else None,
        missing_sessions=missing_sessions,
        missing_days=missing_days,
    )
