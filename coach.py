"""The chat coach: an LLM that can call a few tools. Code does the maths and has the last word:
it writes what was saved and how it compares, answers pain itself and drops replies
with made-up numbers."""
import json
import logging
import math
import re
from collections.abc import Callable
from datetime import date, timedelta

from instructor.core import InstructorRetryException
from openai import OpenAI, OpenAIError
from pydantic import ValidationError

from exercises import UnknownExerciseError, find_in_text, match_exercise, suggest
from progress import Change, Progress, SetEntry, get_progress, missing_fields
from rate_limit import RateLimitError
from workout_parser import WorkoutRecord

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 3
MAX_HISTORY = 10

SYSTEM_PROMPT = """You are a strength training coach inside a workout log. Today is {today}.
Always answer in Turkish, in 1-4 short plain sentences, without lists or headings.

Tools:
- The user reports sets they did: call log_workout.
- The user asks about their past or progress: call get_progress for that exercise.
- Anything else: answer without a tool.

Rules:
- Every number you say must come from a tool result or from the user. Never calculate or estimate one.
- "summary" already says the main result correctly. Do not contradict it.
- "vs_previous" is only the previous session. Speak of a trend only when "trend" is present.
- When "trend" is null, say there is not enough data yet and how many more sessions and days are needed ("needed").
- One weaker session is normal. Do not call it a decline.
- When a tool result lists missing information or an unknown exercise, ask the user about it.
- Do not say whether a workout was saved: the app shows that itself.
- You do not write training programs and do not say which exercise comes next.
- For pain or injury give no training advice: tell the user to see a doctor or physiotherapist.
"""

# After a workout is logged, code writes the numbers and the LLM only adds a remark. In the first
# live test it gave the trend's percentage as the change since the last session, and answered
# an older question again. So this call sees neither the chat nor the raw numbers' names.
COMMENT_PROMPT = """You are a strength training coach. The user logged a workout and already sees the summary below.
Add one short, friendly sentence in Turkish that interprets it. {effort}
Do not use any digits, do not repeat the summary, do not say
whether it was saved, do not call one weaker session a decline, and do not say what to do next."""

TOOLS = [
    {"type": "function", "function": {
        "name": "log_workout",
        "description": "Log sets the user did and compare them with earlier sessions.",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string", "description": "The workout in the user's own words and numbers, e.g. "
                     "'3x8 bench press 100kg'. Add details they gave in earlier messages. Never add your own."},
        }, "required": ["text"]},
    }},
    {"type": "function", "function": {
        "name": "get_progress",
        "description": "Past sessions, trend and whether there is enough data, for one exercise.",
        "parameters": {"type": "object", "properties": {
            "exercise": {"type": "string"},
            # null allowed: gpt-oss-120b sends it, and Groq rejects a call that does not fit the schema
            "days": {"type": ["integer", "null"], "description": "Only look at the last N days. Leave out for the whole history."},
        }, "required": ["exercise"]},
    }},
]

PAIN = re.compile(
    r"\b(ağr[ıi]|agri|acı(yor|dı|di|makta|t)|sakat|incin|incit|burk|sızl|fıtı|yırtıl|pain|hurt|injur)", re.IGNORECASE
)
SETS = re.compile(r"\d\s*(x|×|kg|lb|set|tekrar|rep)", re.IGNORECASE)
PAIN_REPLY = (
    "Ağrı ya da sakatlıkta antrenman tavsiyesi veremem. Ağrıyan bölgeyi zorlama ve "
    "bir doktora ya da fizyoterapiste görün."
)
NO_ANSWER = "Bunu kayıtlarından doğrulayamadım. Hangi egzersizi sorduğunu yazarsan geçmişine bakabilirim."
FIELD_NAMES = {"weight": "ağırlık", "reps": "tekrar"}


def _number(value: float) -> str:
    return f"{value:g}".replace(".", ",")


def _set_text(weight_kg: float, reps: int) -> str:
    return f"{reps} tekrar" if weight_kg == 0 else f"{_number(weight_kg)} kg x {reps}"


def change_facts(change: Change | None) -> dict | None:
    if change is None:
        return None
    facts = change.model_dump(mode="json", exclude={"old", "new"})
    for key, top in (("from", change.old), ("to", change.new)):
        facts[key] = top.model_dump(mode="json")
    facts["weight_change_kg"] = round(change.new.weight_kg - change.old.weight_kg, 1)
    facts["reps_change"] = change.new.reps - change.old.reps
    return facts


def progress_facts(progress: Progress) -> dict:
    """What the LLM gets to see. Small, because every token counts against the free quota."""
    needed = None
    if progress.trend is None:
        needed = {
            "more_sessions": progress.missing_sessions,
            "more_days": progress.missing_days,
            "more_weeks": math.ceil(progress.missing_days / 7),
        }
    return {
        "exercise": progress.exercise,
        "summary": describe(progress),
        "session_count": len(progress.sessions),
        "last_sessions": [
            {**s.top_set.model_dump(mode="json"), "volume_kg": s.volume_kg} for s in progress.sessions[-4:]
        ],
        "vs_previous": change_facts(progress.vs_previous),
        "trend": change_facts(progress.trend),
        "needed": needed,
    }


def describe(progress: Progress) -> str:
    """The same facts written by code, for when the LLM can't be used."""
    name = progress.exercise.capitalize()
    if not progress.sessions:
        return f"{name} için henüz karşılaştırılabilir kaydın yok."
    if progress.vs_previous is None:
        lines = [f"{name}: ilk kaydın, başlangıç noktan bu."]
    else:
        change = progress.vs_previous
        words = {"up": "arttı", "same": "aynı", "down": "düştü", "mixed": "ağırlık ve tekrar ters yönde değişti"}
        percent = f", tahmini 1RM %{_number(abs(change.percent))}" if change.percent else ""
        lines = [
            f"{name}: önceki seansa göre {words[change.direction]} "
            f"({_set_text(change.old.weight_kg, change.old.reps)} → {_set_text(change.new.weight_kg, change.new.reps)}{percent})."
        ]
    if progress.trend:
        words = {"up": "yükseliyor", "same": "sabit", "down": "düşüyor", "mixed": "net değil"}
        lines.append(f"Genel gidişat: {words[progress.trend.direction]}.")
    else:
        needed = [
            f"{count} {unit}"
            for count, unit in ((progress.missing_sessions, "seans"), (progress.missing_days, "gün"))
            if count
        ]
        lines.append(f"Gidişatı yorumlamak için {' ve '.join(needed)} daha gerekiyor.")
    return " ".join(lines)


def numbers_in(text: str) -> set[float]:
    text = re.sub(r"1\s*-?\s*RM", "", text, flags=re.IGNORECASE)
    return {float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", text)}


def only_known_numbers(reply: str, sources: list[str]) -> bool:
    """Whether every number in the reply is in the sources; rounding to a whole number is fine."""
    known = set().union(*(numbers_in(s) for s in sources))
    return numbers_in(reply) <= known | {float(round(n)) for n in known}


class _Turn:
    """What happened while answering one message."""

    def __init__(self, user_texts: list[str]):
        self.user_texts = user_texts
        self.logged = False
        self.status = ""                      # written by code, shown above the reply
        self.results: list[str] = []          # tool results as the LLM saw them
        self.progress: list[Progress] = []


class Coach:
    """parse: text -> record with standard names. save: stores a record, or returns False (demo).
    load_entries: the whole history. before_call: runs before each LLM call and may raise RateLimitError."""

    def __init__(self, client: OpenAI, model: str, parse: Callable[[str], WorkoutRecord],
                 save: Callable[[WorkoutRecord], bool], load_entries: Callable[[], list[SetEntry]],
                 before_call: Callable[[], None]):
        self.client = client
        self.model = model
        self.parse = parse
        self.save = save
        self.load_entries = load_entries
        self.before_call = before_call

    def reply(self, message: str, history: list[dict]) -> str:
        """Answer a message. history: earlier {"role", "content"} messages, oldest first.
        LLM errors are raised only when nothing was logged or looked up yet; after that
        the code-written text is returned, so the user does not log the same workout twice."""
        history = history[-MAX_HISTORY:]
        turn = _Turn([m["content"] for m in history if m["role"] == "user"] + [message])
        if PAIN.search(message):
            return self._reply_to_pain(message, turn)
        try:
            answer = self._run(message, history, turn)
        except (OpenAIError, RateLimitError) as e:
            if not turn.results:
                raise
            logger.warning("coach reply failed after a tool call: %s", e)
            answer = None
        if turn.logged:
            summary = " ".join(describe(p) for p in turn.progress)
            if answer and re.search(r"\d|kayded|kaydet", answer, re.IGNORECASE):
                logger.warning("coach comment dropped: %r", answer)
                answer = None
            answer = f"{summary} {answer.strip()}" if answer else summary
        elif not answer or not only_known_numbers(answer, turn.results + turn.user_texts):
            logger.warning("coach reply replaced by code: %r", answer)
            answer = " ".join(describe(p) for p in turn.progress) or (NO_ANSWER if not turn.status else "")
        return "\n\n".join(part for part in (turn.status, answer) if part)

    def _reply_to_pain(self, message: str, turn: _Turn) -> str:
        """No LLM comment here. A workout in the same message is still logged."""
        if find_in_text(message) and SETS.search(message):
            try:
                self._log_workout(message, turn)
            except (InstructorRetryException, RateLimitError):
                turn.status = "⚠️ Antrenman kaydedilemedi, birazdan tekrar yaz."
        return "\n\n".join(part for part in (turn.status, PAIN_REPLY) if part)

    def _comment(self, turn: _Turn) -> str | None:
        rpe = []
        for old, new in ((p.vs_previous.old, p.vs_previous.new) for p in turn.progress if p.vs_previous):
            # RPE says something only when the work was the same
            if old.rpe and new.rpe and old.rpe != new.rpe and (old.weight_kg, old.reps) == (new.weight_kg, new.reps):
                rpe.append(f"Same weight and reps felt {'easier' if new.rpe < old.rpe else 'harder'} than last time.")
        self.before_call()
        response = self.client.chat.completions.create(
            model=self.model, temperature=0,
            messages=[
                {"role": "system", "content": COMMENT_PROMPT.format(
                    effort="Mention how hard it felt." if rpe else "You do not know how hard it felt, so do not mention effort.")},
                {"role": "user", "content": "\n".join([describe(p) for p in turn.progress] + rpe)},
            ],
        )
        return response.choices[0].message.content

    def _run(self, message: str, history: list[dict], turn: _Turn) -> str | None:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT.format(today=date.today().isoformat())},
            *({"role": m["role"], "content": m["content"]} for m in history),
            {"role": "user", "content": message},
        ]
        calls_left = MAX_TOOL_CALLS
        while True:
            self.before_call()
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=TOOLS, temperature=0,
                tool_choice="auto" if calls_left > 0 else "none",
            )
            answer = response.choices[0].message
            if not answer.tool_calls or calls_left <= 0:
                return answer.content
            messages.append({
                "role": "assistant", "content": answer.content or "",
                "tool_calls": [
                    {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
                    for c in answer.tool_calls
                ],
            })
            for call in answer.tool_calls:
                if calls_left > 0:
                    result = json.dumps(self._call_tool(call.function.name, call.function.arguments, turn), ensure_ascii=False)
                    turn.results.append(result)
                else:
                    result = '{"error": "tool call limit reached"}'
                calls_left -= 1
                logger.info("coach tool %s(%s)", call.function.name, call.function.arguments)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
            if turn.logged:
                return self._comment(turn)

    def _call_tool(self, name: str, arguments: str, turn: _Turn) -> dict:
        try:
            args = json.loads(arguments)
            if name == "log_workout":
                return self._log_workout(str(args["text"]), turn)
            if name == "get_progress":
                return self._get_progress(str(args["exercise"]), args.get("days"), turn)
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
            pass
        return {"error": "invalid tool call"}

    def _log_workout(self, text: str, turn: _Turn) -> dict:
        if turn.logged:
            return {"error": "the workout in this message is already logged"}
        if not only_known_numbers(text, turn.user_texts):
            return {"error": "the text has numbers the user did not give; use only the user's numbers"}
        try:
            record = self.parse(text)
        except ValidationError:
            return {"error": "no exercise found in the text"}
        except UnknownExerciseError as e:
            hint = f" Şunu mu demek istedin: {', '.join(e.suggestions)}?" if e.suggestions else ""
            turn.status = f"⚠️ Kaydedilmedi: '{e.name}' egzersiz listesinde yok.{hint}"
            return {"unknown_exercise": e.name, "suggestions": e.suggestions}

        entries = [
            SetEntry(workout_date=record.workout_date, exercise=e.exercise_name, sets=e.sets, reps=e.reps,
                     weight=e.weight, unit=e.unit, rpe=e.rpe)
            for e in record.exercises
        ]
        missing = {e.exercise: missing_fields(e) for e in entries if missing_fields(e)}
        if missing:
            asked = "; ".join(f"{name}: {', '.join(FIELD_NAMES[f] for f in fields)}" for name, fields in missing.items())
            turn.status = f"⚠️ Henüz kaydedilmedi, eksik bilgi var ({asked})."
            return {"missing_information": missing}

        history = self.load_entries()
        saved = self.save(record)
        turn.logged = True
        turn.status = f"{'✅ Kaydedildi' if saved else '👀 Demo, kaydedilmedi'}: {', '.join(map(_entry_text, entries))}"
        turn.progress = [get_progress(history + entries, name) for name in dict.fromkeys(e.exercise for e in entries)]
        return {"logged": [progress_facts(p) for p in turn.progress]}

    def _get_progress(self, exercise: str, days: int | None, turn: _Turn) -> dict:
        name = match_exercise(exercise)
        if name is None:
            return {"unknown_exercise": exercise, "suggestions": suggest(exercise)}
        since = date.today() - timedelta(days=days) if isinstance(days, int) and 0 < days < 10000 else None
        progress = get_progress(self.load_entries(), name, since)
        turn.progress.append(progress)
        return {"since": since.isoformat() if since else None, **progress_facts(progress)}


def _entry_text(entry: SetEntry) -> str:
    amount = f"{entry.sets}x{entry.reps}" if entry.sets else f"{entry.reps} tekrar"
    weight = f" {_number(entry.weight)} {entry.unit or 'kg'}" if entry.weight else ""
    rpe = f" RPE {_number(entry.rpe)}" if entry.rpe else ""
    return f"{entry.exercise} {amount}{weight}{rpe}"
