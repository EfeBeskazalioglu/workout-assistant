from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import main
from auth import USERNAME
from config import Settings
from database import Base, WorkoutDB
from rate_limit import RateLimiter
from seed_demo import SAMPLES, seed
from workout_parser import ExerciseLLM, WorkoutLLM

AUTH = (USERNAME, "test-password")
anonymous = TestClient(main.app)
client = TestClient(main.app)
client.auth = AUTH
SQUAT = WorkoutLLM(exercises=[ExerciseLLM(exercise_name="squat", sets=3, reps=8, weight=60, unit="kg")])


@pytest.fixture
def demo(monkeypatch):
    """Demo behaviour of the endpoints, with a fake LLM and room for two calls.
    Making SessionLocal fail proves that nothing is saved."""
    fake_llm = MagicMock()
    fake_llm.chat.completions.create.return_value = SQUAT
    monkeypatch.setattr(main.parser, "client", fake_llm)
    monkeypatch.setattr(main.settings, "demo_mode", True)
    monkeypatch.setattr(main, "demo_limiter", RateLimiter(max_calls=2, window_seconds=60))
    monkeypatch.setattr(main, "SessionLocal", MagicMock(side_effect=AssertionError("touched the database")))


@pytest.mark.parametrize("method, path", [
    ("GET", "/ui/"), ("GET", "/ui/config"), ("GET", "/docs"),
    ("POST", "/parse"), ("GET", "/workouts"), ("POST", "/workouts"),
])
def test_no_password_returns_401(method, path):
    response = anonymous.request(method, path, json={"text": "3x8 squat"} if method == "POST" else None)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Basic")


@pytest.mark.parametrize("header", ["Basic", "Basic !!!", "Bearer test-password", "Basic w7zDvMO8"])
def test_malformed_credentials_return_401(header):
    assert anonymous.get("/docs", headers={"Authorization": header}).status_code == 401


def test_wrong_password_returns_401():
    assert anonymous.get("/ui/", auth=(USERNAME, "wrong")).status_code == 401


def test_right_password_opens_ui():
    assert client.get("/ui/").status_code == 200


def test_root_redirects_to_ui():
    response = client.get("/", follow_redirects=False)

    assert response.status_code == 307
    assert response.headers["location"] == "/ui/"


def test_health_needs_no_password():
    assert anonymous.get("/health").status_code == 200


@pytest.mark.parametrize("password", [None, ""])
def test_settings_require_password_unless_demo(monkeypatch, password):
    monkeypatch.delenv("APP_PASSWORD")
    monkeypatch.delenv("DEMO_MODE")
    values = dict(_env_file=None, llm_api_key="x", llm_model="x", llm_base_url="x", database_url="x", app_password=password)

    with pytest.raises(ValidationError):
        Settings(**values)
    assert Settings(**values, demo_mode=True).demo_mode


def test_demo_does_not_save(demo):
    assert client.post("/workouts", json={"text": "3x8 squat"}).status_code == 403
    assert main.submit_workout("3x8 squat 60kg").exercises[0].exercise_name == "squat"


def test_demo_limits_llm_calls(demo):
    codes = [client.post("/parse", json={"text": "3x8 squat"}).status_code for _ in range(3)]

    assert codes == [200, 200, 429]


def test_rate_limiter_allows_calls_again_after_window(monkeypatch):
    now = 0.0
    monkeypatch.setattr("rate_limit.time.monotonic", lambda: now)
    limiter = RateLimiter(max_calls=1, window_seconds=60)
    limiter.check()
    now = 60.0
    limiter.check()


def test_seed_adds_samples_only_once():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        assert seed(session) is True
        assert seed(session) is False
        assert session.query(WorkoutDB).count() == len(SAMPLES)
