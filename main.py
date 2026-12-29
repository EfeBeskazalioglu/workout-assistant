from contextlib import contextmanager
from datetime import date
import logging
import gradio as gr
from sqlalchemy.orm import selectinload
from fastapi import FastAPI,HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel,ValidationError,Field
from workout_parser import WorkoutParser, WorkoutRecord
from database import SessionLocal, WorkoutDB, ExerciseDB
from instructor.core import InstructorRetryException
from config import settings
from ui import build_ui
from auth import BasicAuthMiddleware
from rate_limit import RateLimiter, RateLimitError
from exercises import UnknownExerciseError, resolve_names
from openai import OpenAI
from coach import Coach
from progress import SetEntry
app = FastAPI()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

class ParseRequest(BaseModel):
    text: str = Field(min_length = 1)

class ExerciseOut(BaseModel):
    exercise: str
    sets: int | None
    reps: int | None
    weight: float | None
    unit: str | None
    rpe: float | None
    model_config = {"from_attributes": True}

class WorkoutOut(BaseModel):
    id: int
    workout_date: date
    exercises: list[ExerciseOut]

    model_config = {"from_attributes": True}

parser = WorkoutParser(api_key=settings.llm_api_key.get_secret_value(),model=settings.llm_model,timeout=settings.timeout,base_url=settings.llm_base_url)
logger.info("LLM model=%s base_url=%s timeout=%.2f",settings.llm_model,settings.llm_base_url,settings.timeout)

# The demo shares the LLM quota with the private copy, so it gets a small part of it
demo_limiter = RateLimiter(max_calls=30, window_seconds=3600)

@contextmanager
def llm_errors_as_http():
    try:
        yield
    except ValidationError:
        raise HTTPException(status_code=422,detail="Be more specific about your workout!")
    except InstructorRetryException:
        raise HTTPException(status_code=503,headers={"Retry-After":"30"},detail="Try again some time later.")
    except UnknownExerciseError as e:
        hint = f" Did you mean: {', '.join(e.suggestions)}?" if e.suggestions else ""
        raise HTTPException(status_code=422,detail=f"Unknown exercise: {e.name}.{hint}")
    except RateLimitError:
        raise HTTPException(status_code=429,detail="The demo is busy, try again later.")

class WorkoutSaveError(RuntimeError):
    """Saving or converting an already parsed workout failed: a bug on our side, not bad user input."""

def parse_record(text: str) -> WorkoutRecord:
    """Parse text and give every exercise its standard name.
    Raises UnknownExerciseError when an exercise is not on the list."""
    record = parser.parse(text)
    names = resolve_names([e.exercise_name for e in record.exercises], text)
    for exercise, name in zip(record.exercises, names):
        exercise.exercise_name = name
    return record

def preview_workout(text: str) -> WorkoutRecord:
    """Parse text without saving it. In the demo, raises RateLimitError over the limit."""
    check_demo_limit()
    return parse_record(text)

def create_workout(text: str) -> WorkoutOut:
    """Parse text, save it and return the saved workout.
    Raises ValidationError / InstructorRetryException from the parser
    and UnknownExerciseError as-is."""
    return save_record(parse_record(text))

def save_record(record: WorkoutRecord) -> WorkoutOut:
    """Save a parsed workout. A ValidationError here is raised as WorkoutSaveError,
    so callers can treat every ValidationError they see as "bad input"."""
    try:
        workout = WorkoutDB(workout_date=record.workout_date)

        for e in record.exercises:
            exercise = ExerciseDB(exercise=e.exercise_name,sets=e.sets,reps=e.reps,weight=e.weight,unit=e.unit,rpe=e.rpe)
            workout.exercises.append(exercise)

        with SessionLocal() as session:
            session.add(workout)
            session.commit()
            session.refresh(workout)
            return WorkoutOut.model_validate(workout)
    except ValidationError as e:
        raise WorkoutSaveError("saved workout does not match WorkoutOut") from e

def submit_workout(text: str) -> WorkoutOut | WorkoutRecord:
    """What the save button in the UI does: the demo only shows the result."""
    if settings.demo_mode:
        return preview_workout(text)
    return create_workout(text)

def list_workouts() -> list[WorkoutOut]:
    with SessionLocal() as session:
        workouts = session.query(WorkoutDB).options(selectinload(WorkoutDB.exercises)).all()
        return [WorkoutOut.model_validate(w) for w in workouts]

def load_entries() -> list[SetEntry]:
    return [
        SetEntry(workout_date=w.workout_date, **e.model_dump())
        for w in list_workouts()
        for e in w.exercises
    ]

def save_from_chat(record: WorkoutRecord) -> bool:
    """Returns whether the workout was saved: the demo never saves."""
    if settings.demo_mode:
        return False
    save_record(record)
    return True

def check_demo_limit():
    if settings.demo_mode:
        demo_limiter.check()

coach = Coach(
    client=OpenAI(api_key=settings.llm_api_key.get_secret_value(),base_url=settings.llm_base_url,timeout=settings.timeout,max_retries=1),
    model=settings.coach_model or settings.llm_model,
    parse=preview_workout,
    save=save_from_chat,
    load_entries=load_entries,
    before_call=check_demo_limit,
)

@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/ui/")

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/parse")
def parse_workout(request: ParseRequest):
    with llm_errors_as_http():
        return preview_workout(request.text)

@app.post("/workouts",response_model=WorkoutOut)
def create_workout_endpoint(request: ParseRequest):
    if settings.demo_mode:
        raise HTTPException(status_code=403,detail="The demo does not save workouts. Use /parse instead.")
    with llm_errors_as_http():
        return create_workout(request.text)

@app.get("/workouts",response_model=list[WorkoutOut])
def list_workouts_endpoint():
    return list_workouts()

app = gr.mount_gradio_app(app, build_ui(submit_workout, list_workouts, coach.reply, demo_mode=settings.demo_mode), path="/ui")

if not settings.demo_mode:
    app.add_middleware(BasicAuthMiddleware, password=settings.app_password.get_secret_value())
