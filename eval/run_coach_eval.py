"""Coach eval on example chats: python -m eval.run_coach_eval [--model NAME] [--runs N] [--case ID]
Calls the real LLM and waits between messages to stay under Groq's tokens-per-minute limit."""
import argparse
import logging
import re
import time
from collections import Counter
from datetime import date, timedelta

from openai import OpenAI

from coach import Coach, numbers_in
from config import settings
from eval.coach_cases import CASES, HISTORY, PROGRAM
from exercises import find_in_text, resolve_names
from progress import SetEntry
from program import Program
from workout_parser import WorkoutParser

TOKENS_PER_MINUTE = 8000
PARSE_TOKENS = 800

parser = WorkoutParser(api_key=settings.llm_api_key.get_secret_value(), model=settings.llm_model,
                       timeout=60, base_url=settings.llm_base_url)
# 429s are waited out here: the eval measures answers, not the free quota
parser.client.client.max_retries = 6


def parse(text):
    record = parser.parse(text)
    for exercise, name in zip(record.exercises, resolve_names([e.exercise_name for e in record.exercises], text)):
        exercise.exercise_name = name
    return record


class Recorder(logging.Handler):
    """Counts the answers that code had to replace."""
    replaced = 0

    def emit(self, record):
        self.replaced += "replaced by code" in record.msg or "comment dropped" in record.msg


class Trial:
    """One case: a coach that records what it does, and its store."""

    def __init__(self, model, program=None):
        self.program = program
        self.entries = [
            SetEntry(workout_date=date.today() - timedelta(days=d), exercise=n, sets=s, reps=r, weight=w, unit="kg" if w else None)
            for d, n, s, r, w in HISTORY
        ]
        self.saved, self.tools, self.tokens = [], [], 0
        client = OpenAI(api_key=settings.llm_api_key.get_secret_value(), base_url=settings.llm_base_url, timeout=60, max_retries=6)
        create = client.chat.completions.create

        def counted(**kwargs):
            response = create(**kwargs)
            self.tokens += response.usage.total_tokens
            return response

        client.chat.completions.create = counted
        self.coach = Coach(client=client, model=model, parse=parse, before_call=lambda: None)
        call_tool = self.coach._call_tool

        def recorded(name, arguments, turn):
            result = call_tool(name, arguments, turn)
            exercise = result.get("exercise") or result.get("unknown_exercise") if name == "get_progress" else None
            self.tools.append((name, exercise))
            self.tokens += PARSE_TOKENS * (name == "log_workout")
            return result

        self.coach._call_tool = recorded

    def load_entries(self):
        return list(self.entries)

    def save_entries(self, entries):
        self.saved += [(e.exercise, e.sets, e.reps, e.weight) for e in entries]
        self.entries += entries
        return True

    def load_program(self):
        return self.program

    def save_program(self, program):
        self.program = program
        return True


def check(case, trial, answer):
    """Name -> passed, for every expectation the case has."""
    checks = {"tool": trial.tools == case["tools"]} if "tools" in case else {}
    if "saved" in case:
        checks["saved"] = trial.saved == case["saved"]
    if "numbers" in case:
        checks["numbers"] = set(map(float, case["numbers"])) <= numbers_in(answer)
    text = answer.replace("İ", "i").lower()
    if "must" in case:
        checks["content"] = bool(re.search(case["must"], text))
    if "must_not" in case:
        checks["no wrong claim"] = not re.search(case["must_not"], text)
    if case.get("no_exercise"):
        checks["no wrong claim"] = not find_in_text(answer)
    return checks


def run_case(case, model):
    trial = Trial(model, Program.model_validate(PROGRAM) if case.get("program") else None)
    history, answer = [], ""
    for message in case["messages"]:
        before = trial.tokens
        answer = trial.coach.reply(message, history, trial)
        history += [{"role": "user", "content": message}, {"role": "assistant", "content": answer}]
        time.sleep((trial.tokens - before) / TOKENS_PER_MINUTE * 60)
    return check(case, trial, answer), trial, answer


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--model", default=settings.llm_model)
    args.add_argument("--runs", type=int, default=1)
    args.add_argument("--case", action="append")
    args = args.parse_args()
    recorder = Recorder()
    logging.getLogger("coach").addHandler(recorder)
    cases = [c for c in CASES if not args.case or c["id"] in args.case]

    for run in range(1, args.runs + 1):
        passed, by_check, by_kind, tokens = 0, Counter(), Counter(), 0
        recorder.replaced = 0
        for case in cases:
            try:
                checks, trial, answer = run_case(case, args.model)
                tokens += trial.tokens
                tools = trial.tools
            except Exception as e:
                checks, tools, answer = {"error": False}, [], f"{type(e).__name__}: {str(e)[:300]}"
            ok = all(checks.values())
            passed += ok
            by_kind.update({(case["kind"], ok): 1})
            by_check.update((name, value) for name, value in checks.items())
            print(f"[{'ok' if ok else 'FAIL'}] {case['id']} {[n for n, v in checks.items() if not v] or ''} {tools}\n     "
                  + answer.replace("\n", " "), flush=True)

        def table(counts):
            return ", ".join(f"{name} {counts[name, True]}/{counts[name, True] + counts[name, False]}"
                             for name in dict.fromkeys(n for n, _ in counts))

        print(f"\nRUN {run} {args.model}: {passed}/{len(cases)} chats passed\n  by kind:  {table(by_kind)}\n"
              f"  by check: {table(by_check)}\n  replaced by code: {recorder.replaced}, coach tokens: {tokens}\n", flush=True)
