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
from openai import BadRequestError, OpenAI, OpenAIError
from pydantic import ValidationError

from exercises import UnknownExerciseError, clean, find_in_text, match_exercise, suggest
from progress import Change, Progress, SetEntry, get_progress, missing_fields
from program import Program, exercise_text, next_exercise, program_text, with_standard_names
from rate_limit import RateLimitError
from store import Store
from workout_parser import WorkoutRecord

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 3
MAX_HISTORY = 10

SYSTEM_PROMPT = """You are a strength training coach inside a workout log. Today is {today}.
Always answer in Turkish, in 1-4 short plain sentences, without lists or headings.
Address the user informally as "sen", never as "siz".

Tools:
- The user reports sets they did: call log_workout.
- The user asks about their past or progress: call get_progress for that exercise.
- The user gives their own training program (exercises per day, a plan and not sets they did): call save_program.
- The user asks what to do now or next: call get_next_exercise.
- Anything else: answer without a tool.

Rules:
- Every number you say must come from a tool result or from the user. Never calculate or estimate one.
- "summary" already says the main result correctly. Do not contradict it.
- "period" is the first session of the asked period against its last one. Use it for questions about a period.
- "vs_previous" is only the previous session. Speak of a trend only when "trend" is present.
- When "trend" is null, say there is not enough data yet and how many more sessions and days are needed ("needed").
- One weaker session is normal. Do not call it a decline.
- When a tool result lists missing information or an unknown exercise, ask the user about it.
- Do not say whether a workout was saved: the app shows that itself.
- Never write or suggest a training program. If asked for one, say that you can't, and that the user can
  write their own program here to save it. The same goes for changing one: ask for the whole new program.
- Never say yourself which exercise comes next: only get_next_exercise knows.
- For pain or injury give no training advice: tell the user to see a doctor or physiotherapist.
"""

# Added when code sees that the message is a program, see _is_program
SAVE_NOW = """
The user's last message is their own training program, a plan and not a workout they did. Save all of it with
save_program now and ask nothing. If it names no days, save it as one day called "Gün 1"."""

# After a workout is logged, code writes the numbers and the LLM only adds a remark. In the first
# live test it gave the trend's percentage as the change since the last session, and answered
# an older question again. So this call sees neither the chat nor the raw numbers' names.
COMMENT_PROMPT = """You are a strength training coach. The user logged a workout and already sees the summary below.
Add one short, friendly sentence in Turkish that interprets it. {effort}
Address the user informally as "sen" ("devam et", never "devam edin"). Do not use any digits, do not repeat the summary, do not say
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
            "days": {"type": ["integer", "null"], "description": "Only look at the last N days; a month is 31. Leave out for the whole history."},
        }, "required": ["exercise"]},
    }},
    {"type": "function", "function": {
        "name": "save_program",
        "description": "Save the training program the user wrote. It replaces the current one, so it must be complete.",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string", "description": "The user's name for the day, or 'Gün 1', 'Gün 2'"},
                "exercises": {"type": "array", "items": {"type": "object", "properties": {
                    "exercise": {"type": "string"},
                    "sets": {"type": ["integer", "null"]},
                    "reps": {"type": ["string", "null"], "description": "e.g. '8' or '8-12'"},
                }, "required": ["exercise"]}},
            }, "required": ["name", "exercises"]}},
        }, "required": ["days"]},
    }},
    {"type": "function", "function": {
        "name": "get_next_exercise",
        "description": "The next exercise in the user's saved program, based on what they logged.",
        "parameters": {"type": "object", "properties": {}},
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
PROGRAM_NOT_SAVED = "⚠️ Programın kaydedilemedi. Günleri ve hareketleri tek mesajda tekrar yazar mısın?"
NO_PROGRAM = "Kayıtlı bir programın yok. Kendi programını gün gün yazarsan kaydederim ve sıradaki hareketi söylerim."
# These work on clean() text: lowercase, without Turkish accents
NEXT = re.compile(
    r"\bsirada(ki)?\b.*\b(ne|hangi|hareket\w*|egzersiz\w*|antrenman\w*)\b|\b(ne|hangi)\b.*\bsirada\b"
    r"|\bsimdi (ne|hangi \w+) (yap|calis)\w*"
)
DAY = re.compile(r"\b(gun(u|ler\w*)?|pazartesi|sali|carsamba|persembe|cuma|cumartesi|pazar)\b")
# With one of these the message is a question, a request, a change or a finished workout
NOT_A_PROGRAM = re.compile(
    r"\b(nasil|yaz(ar|sana|abilir)|oner\w*|hazirla\w*|olustur\w*|cikar\w*|ekle\w*|degistir\w*|sil"
    r"|yaptim|yaptik|kaldirdim|bitirdim|calistim)\b"
)
CHANGE_QUESTION = re.compile(r"\b(art|dus|azal|gelis|ilerle|yuksel|degis|guclen)\w*")
FORMAL = re.compile(  # "siz" forms: performansınız, ilerliyorsunuz, koruyun, devam edin
    r"\b(?!henuz\b|yalniz)(siz(in|e|i|den|de|inle)?|\w+(niz|nuz|siniz|sunuz)(i|u|a|e|in|un|da|de|dan|den|la|le)?|\w+y[iu]n"
    r"|edin|olun|yapin|tutun|alin|cikin|bakin|calisin|verin|gidin)\b"
)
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
    if progress.missing_sessions or progress.missing_days:
        needed = {
            "more_sessions": progress.missing_sessions,
            "more_days": progress.missing_days,
            "more_weeks": math.ceil(progress.missing_days / 7),
        }
    if progress.since:
        # Without the other comparisons: the LLM took the trend's numbers for the period's
        changes = {"period": change_facts(progress.period), "trend": progress.trend and progress.trend.direction}
    else:
        changes = {"vs_previous": change_facts(progress.vs_previous), "trend": change_facts(progress.trend)}
    return {
        "exercise": progress.exercise,
        "summary": describe(progress),
        "session_count": len(progress.sessions),
        "last_sessions": [
            {**s.top_set.model_dump(mode="json"), "volume_kg": s.volume_kg} for s in progress.sessions[-4:]
        ],
        **changes,
        "needed": needed,
    }


def _change_text(change: Change) -> str:
    words = {"up": "arttı", "same": "aynı", "down": "düştü", "mixed": "ağırlık ve tekrar ters yönde değişti"}
    percent = f", tahmini 1RM %{_number(abs(change.percent))}" if change.percent else ""
    return (
        f"{words[change.direction]} ({_set_text(change.old.weight_kg, change.old.reps)} → "
        f"{_set_text(change.new.weight_kg, change.new.reps)}{percent})"
    )


def describe(progress: Progress) -> str:
    """The same facts written by code, for when the LLM can't be used."""
    name = progress.exercise.capitalize()
    count = len(progress.sessions)
    if progress.since and count < 2:
        lines = [f"{name}: bu dönemde {'tek seansın var, karşılaştırma yapılamıyor' if count else 'kaydın yok'}."]
    elif progress.period:
        lines = [f"{name}: bu dönemin ilk seansından sonuncusuna {_change_text(progress.period)}, toplam {count} seans."]
    elif not count:
        return f"{name} için henüz karşılaştırılabilir kaydın yok."
    elif progress.vs_previous is None:
        lines = [f"{name}: ilk kaydın, başlangıç noktan bu."]
    else:
        lines = [f"{name}: önceki seansa göre {_change_text(progress.vs_previous)}."]
    needed = [
        f"{count} {unit}"
        for count, unit in ((progress.missing_sessions, "seans"), (progress.missing_days, "gün"))
        if count
    ]
    if progress.trend:
        words = {"up": "yükseliyor", "same": "sabit", "down": "düşüyor", "mixed": "net değil"}
        lines.append(f"Genel gidişat: {words[progress.trend.direction]}.")
    elif needed:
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

    def __init__(self, user_texts: list[str], store: Store):
        self.user_texts = user_texts
        self.store = store
        self.in_pain = any(PAIN.search(text) for text in user_texts)
        self.saved_program = ""               # written by code after save_program
        self.must_save = _is_program(user_texts[-1])
        self.wants_next = bool(NEXT.search(clean(user_texts[-1])))
        self.logged = False
        self.status = ""                      # written by code, shown above the reply
        self.results: list[str] = []          # tool results as the LLM saw them
        self.progress: list[Progress] = []


class Coach:
    """parse: text -> record with standard names.
    before_call: runs before each LLM call and may raise RateLimitError."""

    def __init__(self, client: OpenAI, model: str, parse: Callable[[str], WorkoutRecord],
                 before_call: Callable[[], None]):
        self.client = client
        self.model = model
        self.parse = parse
        self.before_call = before_call

    def reply(self, message: str, history: list[dict], store: Store) -> str:
        """Answer a message. history: earlier {"role", "content"} messages, oldest first.
        LLM errors are raised only when nothing was logged or looked up yet; after that
        the code-written text is returned, so the user does not log the same workout twice."""
        history = history[-MAX_HISTORY:]
        turn = _Turn([m["content"] for m in history if m["role"] == "user"] + [message], store)
        if PAIN.search(message):
            return self._reply_to_pain(message, turn)
        if turn.wants_next and not re.search(r"\d", message) and not find_in_text(message):
            return self._next_text(turn)  # nothing else in the message: code answers, no LLM call
        try:
            answer = self._run(message, history, turn)
        except (OpenAIError, RateLimitError) as e:
            # A 400 on a forced call means the LLM did not make it
            if not turn.results and not (turn.must_save and isinstance(e, BadRequestError)):
                raise
            logger.warning("coach reply failed: %s", e)
            answer = None
        if turn.logged:
            summary = " ".join(describe(p) for p in turn.progress)
            if answer and (re.search(r"\d|kayded|kaydet", answer, re.IGNORECASE) or FORMAL.search(clean(answer))
                           or _praises_a_drop(answer, turn)):
                logger.warning("coach comment dropped: %r", answer)
                answer = None
            answer = f"{summary} {answer.strip()}" if answer else summary
        elif turn.must_save and not turn.saved_program:
            # The LLM's own text is not shown: it said it got a program that was not saved
            logger.warning("program not saved: %r", answer)
            turn.status = turn.status or PROGRAM_NOT_SAVED
            answer = ""
        elif turn.saved_program or (
            turn.wants_next and not turn.status and not turn.progress and not find_in_text(message)
        ):
            answer = turn.saved_program
        elif not answer or not only_known_numbers(answer, turn.results + turn.user_texts) or _misses_period(answer, turn):
            logger.warning("coach reply replaced by code: %r", answer)
            answer = " ".join(describe(p) for p in turn.progress) or (NO_ANSWER if not turn.status else "")
        return "\n\n".join(part for part in (turn.status, answer, self._next_part(turn)) if part)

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
            {"role": "system", "content": SYSTEM_PROMPT.format(today=date.today().isoformat())
             + (SAVE_NOW if turn.must_save else "")},
            *({"role": m["role"], "content": m["content"]} for m in history),
            {"role": "user", "content": _without_next_question(message)},
        ]
        # Code already answers "what is next?" in this message, so the LLM gets neither the question
        # nor the tool. With them it answered that part and forgot to save the program next to it.
        tools = [t for t in TOOLS if not (turn.wants_next and t["function"]["name"] == "get_next_exercise")]
        if turn.must_save:
            tools = [t for t in TOOLS if t["function"]["name"] == "save_program"]
        calls_left = MAX_TOOL_CALLS
        while True:
            choice = "auto" if calls_left > 0 else "none"
            if turn.must_save:
                choice = {"type": "function", "function": {"name": "save_program"}}
            self.before_call()
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=tools, temperature=0, tool_choice=choice,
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
            # A question that names exercises may still hold a program the LLM has to save
            if turn.saved_program or (turn.must_save and (turn.status or calls_left <= 0)):
                return None
            if turn.wants_next and not turn.progress and not find_in_text(message):
                return None

    def _call_tool(self, name: str, arguments: str, turn: _Turn) -> dict:
        try:
            args = json.loads(arguments)
            if name == "log_workout":
                return self._log_workout(str(args["text"]), turn)
            if name == "get_progress":
                return self._get_progress(str(args["exercise"]), args.get("days"), turn)
            if name == "save_program":
                return self._save_program(args, turn)
            if name == "get_next_exercise":
                return self._get_next_exercise(turn)
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError, ValidationError):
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
            turn.status = _unknown_text(e)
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

        history = turn.store.load_entries()
        saved = turn.store.save_entries(entries)
        turn.logged = True
        turn.status = f"{'✅ Kaydedildi' if saved else '👀 Demo, kaydedilmedi'}: {', '.join(map(_entry_text, entries))}"
        turn.progress = [get_progress(history + entries, name) for name in dict.fromkeys(e.exercise for e in entries)]
        return {"logged": [progress_facts(p) for p in turn.progress]}

    def _get_progress(self, exercise: str, days: int | None, turn: _Turn) -> dict:
        name = match_exercise(exercise)
        if name is None:
            return {"unknown_exercise": exercise, "suggestions": suggest(exercise)}
        written = find_in_text(turn.user_texts[-1])
        if len(written) == 1:
            name = written[0]  # the user's word wins over the LLM's reading of it
        since = date.today() - timedelta(days=days) if isinstance(days, int) and 0 < days < 10000 else None
        progress = get_progress(turn.store.load_entries(), name, since)
        turn.progress.append(progress)
        return {"since": since.isoformat() if since else None, **progress_facts(progress)}

    def _save_program(self, args: dict, turn: _Turn) -> dict:
        """The whole program is shown back, so the user can see if the LLM misread it."""
        text = "\n".join(turn.user_texts)
        if not only_known_numbers(json.dumps([d["exercises"] for d in args["days"]]), turn.user_texts):
            return {"error": "the program has numbers the user did not give; leave out what the user did not say"}
        try:
            program = with_standard_names(Program.model_validate(args), text)
        except UnknownExerciseError as e:
            turn.status = _unknown_text(e)
            return {"unknown_exercise": e.name, "suggestions": e.suggestions}
        saved_names = {e.exercise for d in program.days for e in d.exercises}
        forgotten = [name for name in find_in_text(turn.user_texts[-1]) if name not in saved_names]
        if forgotten:
            return {"error": "exercises the user wrote are missing", "missing": forgotten}
        saved = turn.store.save_program(program)
        title = "✅ Programın kaydedildi" if saved else "👀 Demo: programın sadece bu sohbette geçerli"
        turn.status = ""
        turn.saved_program = f"{title}:\n\n{program_text(program)}"
        return {"saved_program": program.model_dump()}

    def _get_next_exercise(self, turn: _Turn) -> dict:
        """Only notes the question. The answer is written at the end, after a program or
        workout in the same message is saved, whatever order the LLM calls the tools in."""
        turn.wants_next = True
        return {"note": "the app shows the next exercise itself"}

    def _next_part(self, turn: _Turn) -> str:
        """The next exercise, when the user asked for it or just logged one of a program."""
        if turn.wants_next and (turn.logged or not turn.status):
            return self._next_text(turn)
        if turn.logged and not turn.in_pain and turn.store.load_program():
            return self._next_text(turn)
        return ""

    def _next_text(self, turn: _Turn) -> str:
        if turn.in_pain:
            return PAIN_REPLY
        program = turn.store.load_program()
        if program is None:
            return NO_PROGRAM
        entries = turn.store.load_entries()
        coming = next_exercise(program, entries, date.today())
        if coming.exercise is None:
            return f"Programında bugünkü hareketler bitti ({coming.day}). Sonraki antrenman: {coming.following_day}."
        text = f"Sıradaki hareket: {exercise_text(coming.exercise)} ({coming.day})."
        sessions = get_progress(entries, coming.exercise.exercise).sessions
        if sessions:
            text += f" Son seferinde: {_set_text(sessions[-1].top_set.weight_kg, sessions[-1].top_set.reps)}."
        return text


def _is_program(message: str) -> bool:
    """Whether the message is the user's own program. Then saving it is not left to the LLM."""
    text = clean(_without_next_question(message))
    if "?" in _without_next_question(message) or NOT_A_PROGRAM.search(text) or CHANGE_QUESTION.search(text):
        return False
    if re.search(r"\d\s*(kg|lb)\b", text) or len(find_in_text(text)) < 2:
        return False
    return bool(re.search(r"\bprogram", text)) or len(DAY.findall(text)) >= 2


def _without_next_question(message: str) -> str:
    parts = re.split(r"(?<=[.!?,;\n])\s+", message)
    kept = [p for p in parts if not NEXT.search(clean(p)) or find_in_text(p) or re.search(r"\d", p)]
    return " ".join(kept) or message


def _praises_a_drop(comment: str, turn: _Turn) -> bool:
    went_down = any(p.vs_previous and p.vs_previous.direction == "down" for p in turn.progress)
    return went_down and bool(re.search(r"\b(ilerle|art|guclen|yuksel|gelis)\w*", clean(comment)))


def _misses_period(answer: str, turn: _Turn) -> bool:
    """Whether the answer to "did it go up this month?" leaves out the period's first or last set."""
    if not CHANGE_QUESTION.search(clean(turn.user_texts[-1])):
        return False
    needed = {
        top.weight_kg or float(top.reps)
        for p in turn.progress if p.period
        for top in (p.period.old, p.period.new)
    }
    return not needed <= numbers_in(answer)


def _unknown_text(error: UnknownExerciseError) -> str:
    hint = f" Şunu mu demek istedin: {', '.join(error.suggestions)}?" if error.suggestions else ""
    return f"⚠️ Kaydedilmedi: '{error.name}' egzersiz listesinde yok.{hint}"


def _entry_text(entry: SetEntry) -> str:
    amount = f"{entry.sets}x{entry.reps}" if entry.sets else f"{entry.reps} tekrar"
    weight = f" {_number(entry.weight)} {entry.unit or 'kg'}" if entry.weight else ""
    rpe = f" RPE {_number(entry.rpe)}" if entry.rpe else ""
    return f"{entry.exercise} {amount}{weight}{rpe}"
