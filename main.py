from contextlib import contextmanager
from datetime import date
import logging
import gradio as gr
from sqlalchemy.orm import selectinload
from fastapi import FastAPI,HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel,ValidationError,Field
from workout_parser import WorkoutParser, WorkoutRecord
from database import SessionLocal, WorkoutDB, ExerciseDB, ProgramDB
from instructor.core import InstructorRetryException
from config import settings
from ui import build_ui
from auth import BasicAuthMiddleware
from rate_limit import RateLimiter, RateLimitError
from exercises import UnknownExerciseError, resolve_names
from openai import OpenAI
from coach import Coach
from progress import SetEntry
from program import Program
from store import DemoStore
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

class DbStore:
    """The coach's store in the private app."""

    def load_entries(self) -> list[SetEntry]:
        return load_entries()

    def save_entries(self, entries: list[SetEntry]) -> bool:
        with SessionLocal() as session:
            workout = WorkoutDB(workout_date=entries[0].workout_date)
            workout.exercises = [ExerciseDB(**e.model_dump(exclude={"workout_date"})) for e in entries]
            session.add(workout)
            session.commit()
        return True

    def load_program(self) -> Program | None:
        with SessionLocal() as session:
            row = session.query(ProgramDB).order_by(ProgramDB.id.desc()).first()
            return Program(days=row.days) if row else None

    def save_program(self, program: Program) -> bool:
        with SessionLocal() as session:
            session.add(ProgramDB(created_on=date.today(), days=program.model_dump()["days"]))
            session.commit()
        return True

def check_demo_limit():
    if settings.demo_mode:
        demo_limiter.check()

coach = Coach(
    client=OpenAI(api_key=settings.llm_api_key.get_secret_value(),base_url=settings.llm_base_url,timeout=settings.timeout,max_retries=1),
    model=settings.coach_model or settings.llm_model,
    parse=preview_workout,
    before_call=check_demo_limit,
)

def coach_reply(message: str, history: list[dict], session: dict) -> str:
    """session: belongs to one browser session; the demo keeps the visitor's data only there."""
    store = DemoStore(session, load_entries) if settings.demo_mode else DbStore()
    return coach.reply(message, history, store)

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

app = gr.mount_gradio_app(app, build_ui(submit_workout, list_workouts, coach_reply, demo_mode=settings.demo_mode), path="/ui")

if not settings.demo_mode:
    app.add_middleware(BasicAuthMiddleware, password=settings.app_password.get_secret_value())
