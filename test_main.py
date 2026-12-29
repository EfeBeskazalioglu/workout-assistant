from datetime import date
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import main
from auth import USERNAME
from database import Base
from progress import SetEntry
from program import Program
from workout_parser import ExerciseLLM, Unit, WorkoutLLM
from instructor.core import InstructorRetryException

AUTH = (USERNAME, "test-password")  # set in conftest.py
client = TestClient(main.app)
client.auth = AUTH


@pytest.fixture
def memory_db(monkeypatch):
    """In-memory SQLite so POST /workouts tests never touch workouts.db."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))


def test_parse_valid_input_returns_200(monkeypatch):
    fake_llm = MagicMock()
    fake_llm.chat.completions.create.return_value = WorkoutLLM(
        exercises=[ExerciseLLM(exercise_name="squat", sets=3, reps=8, weight=60, unit="kg")]
    )
    monkeypatch.setattr(main.parser, "client", fake_llm)

    response = client.post("/parse", json={"text": "3x8 squat 60kg"})

    assert response.status_code == 200
    assert response.json()["exercises"][0]["exercise_name"] == "squat"


def test_parse_empty_list_returns_422(monkeypatch):
    fake_llm = MagicMock()
    fake_llm.chat.completions.create.return_value = WorkoutLLM(exercises=[])
    monkeypatch.setattr(main.parser, "client", fake_llm)
    
    response = client.post("/parse", json={"text":"chest day felt strong"})
    
    assert response.status_code == 422

def test_parse_llm_failure_returns_503(monkeypatch):
    fake_llm = MagicMock()
    fake_llm.chat.completions.create.side_effect = InstructorRetryException("LLM Failed",n_attempts=1,total_usage=0)
    monkeypatch.setattr(main.parser, "client", fake_llm)
    
    response = client.post("/parse", json={"text":"3x8 squat"})

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"

def test_parse_missing_text_returns_422():
    response = client.post("/parse", json={})

    assert response.status_code == 422

def test_parse_empty_text_returns_422():
    response = client.post("/parse", json={"text":""})

    assert response.status_code == 422

def test_ui_returns_200():
    response = client.get("/ui")

    assert response.status_code == 200

def test_create_workout_parse_error_returns_422(monkeypatch, memory_db):
    fake_llm = MagicMock()
    fake_llm.chat.completions.create.return_value = WorkoutLLM(exercises=[])
    monkeypatch.setattr(main.parser, "client", fake_llm)

    response = client.post("/workouts", json={"text":"chest day felt strong"})

    assert response.status_code == 422

def test_create_workout_save_validation_error_returns_500(monkeypatch, memory_db):
    fake_llm = MagicMock()
    fake_llm.chat.completions.create.return_value = WorkoutLLM(
        exercises=[ExerciseLLM(exercise_name="squat", sets=3, reps=8, weight=60, unit="kg")]
    )
    monkeypatch.setattr(main.parser, "client", fake_llm)
    # Make the WorkoutOut conversion fail with a real pydantic ValidationError
    real_validate = main.WorkoutOut.model_validate
    monkeypatch.setattr(main.WorkoutOut, "model_validate", lambda obj: real_validate({}))

    server_errors_as_500 = TestClient(main.app, raise_server_exceptions=False)
    server_errors_as_500.auth = AUTH
    response = server_errors_as_500.post("/workouts", json={"text":"3x8 squat 60kg"})

    assert response.status_code == 500


def fake_parser(monkeypatch, name):
    fake_llm = MagicMock()
    fake_llm.chat.completions.create.return_value = WorkoutLLM(
        exercises=[ExerciseLLM(exercise_name=name, sets=3, reps=8, weight=60, unit="kg")]
    )
    monkeypatch.setattr(main.parser, "client", fake_llm)


def test_create_workout_saves_the_standard_name(monkeypatch, memory_db):
    fake_parser(monkeypatch, "bench")

    response = client.post("/workouts", json={"text": "3x8 bench 60kg"})

    assert response.json()["exercises"][0]["exercise"] == "bench press"


def test_unknown_exercise_returns_422_and_is_not_saved(monkeypatch, memory_db):
    fake_parser(monkeypatch, "zercher squat")

    response = client.post("/workouts", json={"text": "3x8 zercher squat 60kg"})

    assert response.status_code == 422
    assert "zercher squat" in response.json()["detail"]
    assert client.get("/workouts").json() == []


def test_db_store_keeps_workouts_and_the_newest_program(memory_db):
    store = main.DbStore()
    entries = [SetEntry(workout_date=date(2026, 12, 1), exercise="squat", sets=3, reps=8, weight=60, unit=Unit.KG)]
    assert store.load_program() is None

    assert store.save_entries(entries) is True
    for name in ("old", "new"):
        assert store.save_program(Program.model_validate({"days": [{"name": name, "exercises": [{"exercise": "squat", "reps": "8-12"}]}]}))

    assert store.load_entries() == entries
    assert store.load_program().days[0].name == "new"


def test_demo_chat_stays_in_the_session(monkeypatch):
    monkeypatch.setattr(main.settings, "demo_mode", True)
    monkeypatch.setattr(main, "SessionLocal", MagicMock(side_effect=AssertionError("touched the database")))
    monkeypatch.setattr(main, "load_entries", lambda: [])
    seen = []
    monkeypatch.setattr(main.coach, "reply", lambda message, history, store: seen.append(store) or "ok")
    mine, other = {}, {}
    main.coach_reply("hi", [], mine)
    main.coach_reply("hi", [], other)

    entry = SetEntry(workout_date=date(2026, 12, 1), exercise="squat", reps=8, weight=60)
    program = Program.model_validate({"days": [{"name": "A", "exercises": [{"exercise": "squat"}]}]})
    assert seen[0].save_entries([entry]) is False
    assert seen[0].save_program(program) is False

    assert (seen[0].load_entries(), seen[0].load_program()) == ([entry], program)
    assert (seen[1].load_entries(), seen[1].load_program()) == ([], None)
