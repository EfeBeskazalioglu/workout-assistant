from sqlalchemy import JSON,create_engine,ForeignKey
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column,sessionmaker,relationship
from datetime import date
from typing import Optional
from config import settings

# Neon closes idle connections, so test each one before using it
engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine)

class Base(DeclarativeBase):
    pass

class WorkoutDB(Base):
    __tablename__ = "workouts"

    id: Mapped[int] = mapped_column(primary_key=True)
    workout_date: Mapped[date]
    exercises: Mapped[list["ExerciseDB"]] = relationship(back_populates="workout")

class ExerciseDB(Base):
    __tablename__ = "exercises"

    id: Mapped[int] = mapped_column(primary_key=True)
    workout_id: Mapped[int] = mapped_column(ForeignKey("workouts.id"))
    exercise: Mapped[str]
    sets: Mapped[int | None]
    reps: Mapped[int | None]
    weight: Mapped[float | None]
    unit: Mapped[str | None]
    rpe: Mapped[float | None]
    workout: Mapped["WorkoutDB"] = relationship(back_populates="exercises")

class ProgramDB(Base):
    """A training program. A new one is added as a new row and the newest is used, so nothing is lost."""
    __tablename__ = "programs"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_on: Mapped[date]
    days: Mapped[list] = mapped_column(JSON)
