# Workout Assistant

FastAPI service that turns plain-language workout logs into validated records
(LLM via Instructor → Pydantic → SQLAlchemy), with a Gradio UI at `/ui`.
See `README.md` for the overview and `failures.md` for known failure modes.

## Commands

- Tests: `python -m pytest` (LLM is mocked, no network)
- Dev server: `python -m fastapi dev main.py`
- Migrations: `python -m alembic upgrade head`
- Eval: `python -m eval.run_eval` (calls the real LLM, ~3.5 min, rate limited; run only when asked)
- Use the `.venv` interpreter. Windows: `.venv/Scripts/python`.

## Architecture rules

- Naming suffix = layer: `*LLM` (schema the model sees), `*Record` (internal model),
  `*DB` (SQLAlchemy), `*Out` (API output), `*Request` (API input).
- The LLM-facing schema has no `min_length` and no date. Such checks belong to
  `WorkoutRecord`: a constraint in the LLM schema once made the model invent an exercise.
- Endpoint logic lives in plain functions (`create_workout`, `list_workouts`) that know
  nothing about HTTP and let exceptions through. The caller translates them:
  endpoints to 422/503, Gradio to `gr.Error`.
- `WorkoutSaveError` separates our bug (500) from bad user input (`ValidationError`, 422).
- `WorkoutParser` and `build_ui` take their dependencies as parameters.
  Settings enter only through `main.py`; `database.py` reads the database URL.
- Schema changes go through an Alembic migration, never `create_all`.
  Migrations must work on both SQLite and Postgres (batch mode).
- Fix failures in the schema or code before adding prompt instructions.
  A prompt or model change needs a before/after eval in `eval/results.md`.

## Tests

- Mock only the LLM client: `monkeypatch.setattr(main.parser, "client", MagicMock())`.
- Tests that touch the database use the `memory_db` fixture (in-memory SQLite).
- `import main` needs the `LLM_*` and `DATABASE_URL` environment variables; CI sets dummies.

## Git

- Never commit to `main`. One feature branch per task → PR → CI green → squash merge.
- Conventional Commits, imperative subject, 50 characters or fewer.
- Never commit or print `.env`, API keys or the Neon URL.
- After adding a package, update `requirements.txt` as UTF-8/ASCII
  (PowerShell `>` writes UTF-16 and breaks pip).
