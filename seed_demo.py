"""Fill the demo database with sample workouts: python seed_demo.py"""
from datetime import date, timedelta

from config import settings
from database import ExerciseDB, SessionLocal, WorkoutDB

# days ago -> (exercise, sets, reps, weight in kg, rpe)
SAMPLES = {
    9: [("squat", 3, 8, 60, 7), ("bench press", 3, 8, 45, 7.5)],
    7: [("deadlift", 3, 5, 80, 8), ("overhead press", 3, 8, 30, None)],
    4: [("squat", 3, 8, 62.5, 7.5), ("bench press", 3, 8, 47.5, 8)],
    2: [("deadlift", 3, 5, 85, 8.5), ("pull-up", 3, 6, None, 9)],
}


def seed(session) -> bool:
    """Add the samples if there are no workouts yet. Returns whether it added them."""
    if session.query(WorkoutDB).first():
        return False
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
        print("sample workouts added" if seed(session) else "database already has workouts")
