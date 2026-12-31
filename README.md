# Workout Assistant
![tests](https://github.com/EfeBeskazalioglu/workout-assistant/actions/workflows/tests.yml/badge.svg)

An AI fitness assistant that turns plain-language workout logs into structured, validated records.

*"benched 135 lbs for 5 reps"* → `{exercise: "bench press", reps: 5, weight: 135, unit: "lb"}`

**[Live demo](https://workout-assistant-q07p.onrender.com/ui/)**: chat with a coach that logs your workout and compares it with (sample) earlier sessions. Nothing you enter is saved. The interface is in Turkish. It runs on a free plan that sleeps when idle, so the first load can take about a minute.

**Status:** LLM service, tests, CI, a first eval, Postgres with migrations, a web UI and a live demo are done. Next: strict structured outputs.

## How it works

```
POST text → FastAPI → LLM (via Instructor, JSON schema mode) → Pydantic validation → Postgres (Neon)
```

- **Schema-constrained output:** the model must answer in a Pydantic schema, sent by [Instructor](https://python.useinstructor.com/) in JSON schema mode and validated on return. It can't return free text; when its output doesn't fit the schema, the provider rejects it (see B4 under known limitations).
- **Two-layer schema:** the model only sees `WorkoutLLM` (the exercises). The application model `WorkoutRecord` adds fields the model should never invent, like the workout date, and runs checks such as "at least one exercise" after the model answers.
- **Constrained fields:** units are an enum (`kg` / `lb`), exercise names are normalised, and missing values stay `null` instead of being guessed.
- **Provider-agnostic:** works with any OpenAI-compatible endpoint, configured through three environment variables. It currently runs on [Groq](https://groq.com) with `openai/gpt-oss-20b` (under 1 s per call).
- **Logging:** every LLM call is logged with its duration; failures are logged with the upstream error, which is never sent to the client.
- **Database and migrations:** the database URL comes from the environment — SQLite locally, Postgres on [Neon](https://neon.com) in production. The schema is managed with [Alembic](https://alembic.sqlalchemy.org/) migrations, not `create_all`, so existing tables can change without losing data. Migrations run in batch mode, so the same files work on SQLite (which can't alter a column) and on Postgres.

## Coach

The chat at `/ui` is an LLM with four tools (`log_workout`, `get_progress`, `save_program`, `get_next_exercise`) in a plain Python loop with at most 3 tool calls per message.

- **Code does the maths.** Estimated 1RM (Epley), volume, comparison and trend are tested Python functions. After a log, code writes the numbers and the LLM only adds a short remark without digits.
- **No made-up numbers.** An answer with a number that is not in the records or the user's messages is replaced by text from code. This checks that a number exists, not that it is used in the right place.
- **Enough data first.** The second session is compared with the previous one. A trend needs 3 sessions over at least 14 days; until then the coach says what is missing.
- **Asks instead of guessing.** A missing weight or rep count, or an unknown exercise, is asked about and not saved.
- **Your program, not its own.** Write your training program in the chat and the coach saves it and tells you what comes next, based on what you logged. It never writes a program, and it rejects exercises or numbers you did not write.
- **Pain or injury** gets a fixed reply that points to a doctor or physiotherapist, without the LLM.

Example, with the demo's sample workouts:

> **You:** 3x8 bench press 55kg
> **Coach:** Bench press: önceki seansa göre arttı (52,5 kg x 8 → 55 kg x 8, tahmini 1RM %4,8). Genel gidişat: yükseliyor. İyi bir gelişme gösteriyorsun!
>
> *(Up from the previous session, estimated 1RM +4.8%. Overall trend: rising. You are making good progress!)*

**Eval:** 25 example chats, checked by code for the right tool, what was saved, the right numbers, no trend claim on too little data, and a referral for pain. `openai/gpt-oss-120b` passed **23/25 in one full run** (30 Dec 2026). One of the two misses was a correct answer that the check did not accept ("two sessions" written as a word). The other was a real bug: a program was not saved when the same message also asked what is next. The first fix passed three repeats but failed on the live demo, so code now recognises a program and forces the save: 11 out of 11 tries with 7 differently worded programs. The full set has not been run again since. Details: [eval/coach_results.md](eval/coach_results.md).

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness check |
| `POST` | `/parse` | Parse a log into a structured record, without saving it |
| `POST` | `/workouts` | Parse a log and save it (`403` in demo mode) |
| `GET` | `/workouts` | List all saved workouts with their exercises |

Request body for both `POST` endpoints:

```json
{"text": "3x8 squat at 60kg, then 3x10 bench at 40kg"}
```

### Error codes

| Code | When | Why this code |
|---|---|---|
| `422` | The input has no recognisable exercise (e.g. *"chest day felt strong"*), or one that is not on the exercise list | The client can fix it by sending a more specific log |
| `503` + `Retry-After` | The LLM provider timed out or hit its rate limit | The problem is on the server side and temporary; the same request may succeed later |

## Private and demo mode

The same code runs in two ways:

- **Private (default):** everything except `/health` asks for a username (`efe`) and `APP_PASSWORD` (HTTP Basic). The server refuses to start without a password.
- **Demo (`DEMO_MODE=true`):** no password. Text is parsed by the real LLM but never saved, and all visitors share 30 LLM calls per hour (`429` after that). Use a separate database, filled with sample workouts by `python seed_demo.py`.

The `Dockerfile` runs the demo: it applies the migrations, adds the sample workouts to an empty database and serves on `$PORT`. It needs the `LLM_*` variables, `DATABASE_URL` and `DEMO_MODE=true`.

## Evaluation

The eval set is 20 real workout logs from my own training, labelled by hand into 33 expected records using written [labelling rules](eval/labeling_rules.md). Each model record is matched to the label it shares the most fields with, so a misspelt exercise name doesn't hide correct numbers. Then three things are scored:

| Metric | Question | Baseline |
|---|---|---|
| Recall | How many labelled records did the model capture? | 82% (27/33) |
| Precision | How many of the model's records are real? | 93% (27/29) |
| Field accuracy | On matched records, how often is each field right? A value the model invents for an empty field counts as wrong. | exercise 63–70% · sets 44–59% · reps 78–89% · weight 74–85% · unit 52–70% · rpe 89% |

Baseline: current prompt, `openai/gpt-oss-20b` on Groq, range over 3 runs. With identical settings, field scores move by 2–4 records from run to run, so a change only counts if it moves a field outside this range.

First experiment: a prompt explaining the `AxB` notation (`60x6` = 60 kg × 6 reps, not 6 sets × 60 reps) raised `sets` accuracy to 82–89%, but made schema rejections (B4) far more frequent and recall fell to 55–73%. A single-input test confirmed it: the same log failed 0/5 times with the old prompt and 4/5 with the new one. The prompt was reverted; strict structured outputs come first. All runs are in [`eval/results.md`](eval/results.md).

```bash
python -m eval.run_eval   # full eval, ~3.5 min (rate limit)
python -m eval.probe      # one input, old vs new prompt
python -m pytest          # unit tests, LLM mocked
```

## Failure log

[`failures.md`](failures.md) is the core of this project. It records every way the model broke across runs, with the input, the output, and whether the issue is closed. It currently tracks 22 failure modes. Examples:

- A schema constraint (`min_length=1`) pushed the model to *hallucinate* a fake exercise instead of honestly returning an empty list. The fix was to move that check from the LLM-facing schema to the application model.
- Calls took 30–50 s. Switching providers didn't help; measuring did: Instructor's default tool-calling mode was silently retrying because the model kept renaming schema fields. JSON schema mode brought calls under 1 s.
- `temperature=0` did not make the output deterministic: the same input sometimes dropped a field it had filled in on another run.

The rule this project follows: fix failures in the schema and the code, not by adding more instructions to the prompt.

## Known limitations

- **Fixed exercise list:** names are matched to about 50 standard exercises, in English and Turkish ("mekik" = sit-up). An exercise that is not on the list is rejected with a suggestion instead of being saved under a new name.
- **Fields are sometimes dropped** even when stated in the input (A5). Now measured: see field accuracy above.
- **Schema rejections:** some inputs make the model produce output that doesn't fit the schema, and Groq returns `400 json_validate_failed` (B4). One eval input fails on every run. Cause: Groq's default best-effort structured outputs; Instructor doesn't request strict mode. Planned: strict mode (constrained decoding).
- **`AxB` notation** is often read as sets × reps, so the weight is lost (A8). A prompt fix works but triggers B4; it waits for strict mode.
- **Rate limit:** the free Groq tier allows 100 requests per day and about 11 per minute for each model. A chat message costs 2-3 requests, so on a busy day the demo can run out. Near the limit, requests slow down to 4–5 s while the SDK retries; past it, the API returns `503` (D4).

## Setup

1. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

2. Create your environment file and fill it in. Get a free Groq API key at [console.groq.com/keys](https://console.groq.com/keys).

   ```bash
   cp .env.example .env
   ```

   ```
   LLM_API_KEY=your-groq-key
   LLM_BASE_URL=https://api.groq.com/openai/v1
   LLM_MODEL=openai/gpt-oss-20b
   DATABASE_URL=sqlite:///workouts.db
   APP_PASSWORD=a-long-random-password
   ```

   Optional: `COACH_MODEL` (model for the chat, `LLM_MODEL` when not set), `TIMEOUT` (seconds per LLM call, default 15). For Postgres, use a URL of the form `postgresql+psycopg://user:password@host/db?sslmode=require`.

3. Create the tables:

   ```bash
   alembic upgrade head
   ```

4. Start the server:

   ```bash
   fastapi dev main.py
   ```

5. Open the interactive docs at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) and try the endpoints.

Settings are read once at startup, so restart the server after changing `.env`.

## Roadmap

- [x] LLM parsing into validated structured data
- [x] FastAPI service with error handling and logging
- [x] Tests with a mocked LLM, run in CI on every pull request
- [x] Eval set built from real logs, with per-field accuracy reported as a rate
- [x] Postgres (Neon) with Alembic migrations
- [x] Web UI and a live deployment
- [ ] Strict structured outputs, then the `AxB` prompt fix re-measured
- [ ] Retrieval over a known exercise list and an agent that answers questions about your training history

## Stack

Python · FastAPI · Pydantic · pydantic-settings · Instructor · OpenAI SDK · SQLAlchemy · Alembic · PostgreSQL (Neon) · SQLite · pytest · Gradio · Docker · Render · GitHub Actions
