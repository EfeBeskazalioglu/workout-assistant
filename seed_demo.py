"""Fill the demo database with sample workouts: python seed_demo.py"""
from datetime import date, timedelta

from sqlalchemy import text

from config import settings
from database import ExerciseDB, SessionLocal, WorkoutDB

# days ago -> (exercise, sets, reps, weight in kg, rpe)
# squat, bench press: enough data for a trend. overhead press: not enough yet.
SAMPLES = {
    30: [("squat", 3, 8, 55, 7), ("bench press", 3, 8, 45, 7.5)],
    27: [("deadlift", 3, 5, 75, 8), ("pull-up", 3, 5, None, 9)],
    23: [("squat", 3, 8, 57.5, 7.5), ("bench press", 3, 8, 47.5, 8)],
    20: [("deadlift", 3, 5, 80, 8), ("pull-up", 3, 6, None, 9)],
    16: [("squat", 3, 8, 60, 8), ("bench press", 3, 8, 47.5, 7.5)],
    9: [("squat", 3, 8, 60, 7), ("bench press", 3, 8, 50, 8)],
    7: [("deadlift", 3, 5, 80, 7.5), ("overhead press", 3, 8, 30, None)],
    4: [("squat", 3, 8, 62.5, 7.5), ("bench press", 3, 8, 52.5, 8.5)],
    2: [("deadlift", 3, 5, 85, 8.5), ("pull-up", 3, 7, None, 9)],
}
# The first version, still in the deployed demo database
OLD_SAMPLES = {
    9: [("squat", 3, 8, 60, 7), ("bench press", 3, 8, 45, 7.5)],
    7: [("deadlift", 3, 5, 80, 8), ("overhead press", 3, 8, 30, None)],
    4: [("squat", 3, 8, 62.5, 7.5), ("bench press", 3, 8, 47.5, 8)],
    2: [("deadlift", 3, 5, 85, 8.5), ("pull-up", 3, 6, None, 9)],
}


def _is_sample_data(workouts: list[WorkoutDB], samples: dict) -> bool:
    """Whether the workouts are exactly these samples, on any start date. Repeated samples
    count too: before the lock in seed(), two servers starting together wrote them twice."""
    newest, last = max(w.workout_date for w in workouts), min(samples)
    stored = {
        ((newest - w.workout_date).days + last,
         tuple(sorted(((e.exercise, e.sets, e.reps, e.weight, e.rpe) for e in w.exercises), key=str)))
        for w in workouts
    }
    return stored == {(days, tuple(sorted(rows, key=str))) for days, rows in samples.items()}


def seed(session) -> bool:
    """Write the samples with fresh dates, so the demo does not get old.
    Existing workouts are replaced only when they are our own samples; anything else
    is left alone. Returns whether the samples were written."""
    if session.get_bind().dialect.name == "postgresql":
        # Render can start two copies at once; the second waits here until the first commits
        session.execute(text("SELECT pg_advisory_xact_lock(20261229)"))
    workouts = session.query(WorkoutDB).all()
    if workouts and not any(_is_sample_data(workouts, s) for s in (SAMPLES, OLD_SAMPLES)):
        return False
    for workout in workouts:
        for exercise in workout.exercises:
            session.delete(exercise)
        session.delete(workout)
    for days_ago, exercises in SAMPLES.items():
        workout = WorkoutDB(workout_date=date.today() - timedelta(days=days_ago))
        for name, sets, reps, weight, rpe in exercises:
            unit = "kg" if weight is not None else None
            workout.exercises.append(
                ExerciseDB(exercise=name, sets=sets, reps=reps, weight=weight, unit=unit, rpe=rpe)
            )
        session.add(workout)
    session.commit()
    return True


if __name__ == "__main__":
    if not settings.demo_mode:
        raise SystemExit("DEMO_MODE is off: refusing to add sample data to a real database")
    with SessionLocal() as session:
        print("sample workouts added" if seed(session) else "database has other workouts, left as it is")
