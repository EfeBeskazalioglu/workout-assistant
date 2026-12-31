import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from openai import BadRequestError, OpenAIError

from coach import MAX_TOOL_CALLS, NO_PROGRAM, PAIN_REPLY, PROGRAM_NOT_SAVED, SAVE_NOW, Coach, only_known_numbers
from exercises import UnknownExerciseError
from progress import SetEntry
from program import Program
from rate_limit import RateLimitError
from workout_parser import ExerciseLLM, WorkoutRecord

TODAY = date.today()
HISTORY = [
    SetEntry(workout_date=TODAY - timedelta(days=d), exercise="bench press", sets=3, reps=8, weight=w, unit="kg")
    for d, w in [(20, 90), (10, 95)]
]


def calls(*tools):
    """An LLM answer that calls tools, given as (name, arguments)."""
    return [SimpleNamespace(id=str(i), function=SimpleNamespace(name=n, arguments=json.dumps(a))) for i, (n, a) in enumerate(tools)]


class FakeStore:
    def __init__(self, entries, saves, program):
        self.entries, self.program = list(entries), program
        self.save_entries = MagicMock(side_effect=lambda new: self.entries.extend(new) or saves)
        self.save_program = MagicMock(return_value=saves)

    def load_entries(self):
        return list(self.entries)

    def load_program(self):
        return self.program


@pytest.fixture
def make_coach():
    """A coach whose LLM gives these answers: a string, a list of tool calls or an exception."""
    def make(*answers, exercise=("bench press", 3, 8, 100), entries=HISTORY, saves=True, parse_error=None, program=None):
        client = MagicMock()
        client.chat.completions.create.side_effect = [
            a if isinstance(a, Exception) else SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=a if isinstance(a, str) else None, tool_calls=a if isinstance(a, list) else None))])
            for a in answers
        ]
        name, sets, reps, weight = exercise
        record = WorkoutRecord(exercises=[ExerciseLLM(exercise_name=name, sets=sets, reps=reps, weight=weight, unit="kg" if weight else None)])
        coach = Coach(client=client, model="test", parse=MagicMock(return_value=record, side_effect=parse_error), before_call=MagicMock())
        coach.store = FakeStore(entries, saves, program)
        coach.save = coach.store.save_entries
        coach.reply = lambda message, history: Coach.reply(coach, message, history, coach.store)
        return coach
    return make


LOG = calls(("log_workout", {"text": "3x8 bench 100kg"}))


def tool_result(coach):
    return json.loads(coach.client.chat.completions.create.call_args.kwargs["messages"][-1]["content"])


def test_log_workout_saves_and_code_writes_the_numbers(make_coach):
    coach = make_coach(LOG, "Güzel ilerleme!")

    reply = coach.reply("3x8 bench 100kg", [])

    coach.save.assert_called_once()
    assert reply == (
        "✅ Kaydedildi: bench press 3x8 100 kg\n\n"
        "Bench press: önceki seansa göre arttı (95 kg x 8 → 100 kg x 8, tahmini 1RM %5,3). "
        "Genel gidişat: yükseliyor. Güzel ilerleme!"
    )


def test_comment_call_does_not_see_the_chat(make_coach):
    coach = make_coach(LOG, "Güzel!")
    coach.reply("3x8 bench 100kg", [{"role": "user", "content": "squat'ım arttı mı?"}])

    sent = coach.client.chat.completions.create.call_args.kwargs
    assert "squat" not in str(sent["messages"]) and "tools" not in sent


def test_too_little_data_tells_what_is_missing(make_coach):
    coach = make_coach(calls(("get_progress", {"exercise": "bench"})), "2 seans ve 14 gün daha lazım.", entries=HISTORY[:1])

    assert "14 gün" in coach.reply("bench'im nasıl gidiyor?", [])
    facts = tool_result(coach)
    assert facts["trend"] is None
    assert facts["needed"] == {"more_sessions": 2, "more_days": 14, "more_weeks": 2}


@pytest.mark.parametrize("comment", ["Harika, %10 arttı!", "Antrenmanın kaydedildi."])
def test_comment_with_numbers_or_a_save_claim_is_dropped(make_coach, comment):
    assert make_coach(LOG, comment, saves=False).reply("3x8 bench 100kg", []).endswith("Genel gidişat: yükseliyor.")


def test_made_up_number_is_replaced_by_code_text(make_coach):
    look = calls(("get_progress", {"exercise": "bench"}))
    reply = make_coach(look, "Harika, 1RM'in 147 kg!").reply("bench'im nasıl?", [])

    assert "147" not in reply
    assert "Bench press: önceki seansa göre arttı (90 kg x 8 → 95 kg x 8" in reply


def test_made_up_number_without_a_tool_is_not_shown(make_coach):
    assert "120" not in make_coach("Bench'in 120 kg.").reply("bench'im nasıl?", [])


def test_demo_compares_but_says_it_did_not_save(make_coach):
    reply = make_coach(LOG, "Arttı.", saves=False).reply("3x8 bench 100kg", [])

    assert reply.startswith("👀 Demo, kaydedilmedi: bench press 3x8 100 kg")


def test_missing_weight_is_asked_and_not_saved(make_coach):
    coach = make_coach(calls(("log_workout", {"text": "3x8 bench"})), "Kaç kilo?", exercise=("bench press", 3, 8, None))

    reply = coach.reply("3x8 bench", [])

    coach.save.assert_not_called()
    assert "eksik bilgi var (bench press: ağırlık)" in reply


def test_unknown_exercise_is_asked_and_not_saved(make_coach):
    coach = make_coach(LOG, "Hangisi?", parse_error=UnknownExerciseError("zercher squat", ["squat"]))

    assert "'zercher squat' egzersiz listesinde yok" in coach.reply("3x8 bench 100kg", [])
    coach.save.assert_not_called()


def test_llm_cannot_log_numbers_the_user_did_not_give(make_coach):
    coach = make_coach(calls(("log_workout", {"text": "3x8 bench 110kg"})), "Kaç kilo?")

    coach.reply("3x8 bench yaptım", [])

    coach.parse.assert_not_called()
    coach.save.assert_not_called()


def test_numbers_from_earlier_messages_can_be_logged(make_coach):
    coach = make_coach(LOG, "Arttı.")
    coach.reply("100kg", [{"role": "user", "content": "3x8 bench"}, {"role": "assistant", "content": "Kaç kilo?"}])

    coach.save.assert_called_once()


def test_one_message_is_logged_only_once(make_coach):
    coach = make_coach(LOG + LOG, "Arttı.")
    coach.reply("3x8 bench 100kg", [])

    coach.save.assert_called_once()


@pytest.mark.parametrize("error", [OpenAIError("down"), RateLimitError("limit")])
def test_llm_failure_after_saving_still_answers(make_coach, error):
    coach = make_coach(LOG, error)

    reply = coach.reply("3x8 bench 100kg", [])

    coach.save.assert_called_once()
    assert "✅ Kaydedildi" in reply and "önceki seansa göre arttı" in reply


def test_llm_failure_before_any_tool_is_raised(make_coach):
    with pytest.raises(OpenAIError):
        make_coach(OpenAIError("down")).reply("3x8 bench 100kg", [])


def test_tool_calls_are_limited(make_coach):
    look = calls(("get_progress", {"exercise": "bench"}))
    coach = make_coach(*[look] * MAX_TOOL_CALLS, "Bitti.")

    coach.reply("bench'im nasıl?", [])

    create = coach.client.chat.completions.create
    assert create.call_count == MAX_TOOL_CALLS + 1
    assert create.call_args.kwargs["tool_choice"] == "none"
    assert coach.before_call.call_count == MAX_TOOL_CALLS + 1


def test_get_progress_uses_the_period(make_coach):
    coach = make_coach(calls(("get_progress", {"exercise": "bench", "days": 15})), "Tek seans var.")
    coach.reply("bench son 15 günde arttı mı?", [])

    assert tool_result(coach)["session_count"] == 1


@pytest.mark.parametrize("name, arguments", [("get_progress", "not json"), ("get_progress", "{}"), ("get_progress", "[]"), ("nope", "{}")])
def test_invalid_tool_call_does_not_crash(make_coach, name, arguments):
    call = SimpleNamespace(id="1", function=SimpleNamespace(name=name, arguments=arguments))
    coach = make_coach([call], "Tekrar yazar mısın?")

    assert coach.reply("bench?", []) == "Tekrar yazar mısın?"
    assert tool_result(coach) == {"error": "invalid tool call"}


@pytest.mark.parametrize("message", ["Omzum ağrıyor, ne yapayım?", "Dizim acıyor", "belimi sakatladım", "my knee hurts"])
def test_pain_gets_a_fixed_reply_without_the_llm(make_coach, message):
    coach = make_coach()

    assert coach.reply(message, []) == PAIN_REPLY
    coach.client.chat.completions.create.assert_not_called()


def test_workout_with_pain_is_logged_without_a_comment(make_coach):
    coach = make_coach()

    reply = coach.reply("3x8 bench 100kg yaptım ama omzum ağrıdı", [])

    coach.save.assert_called_once()
    assert reply == f"✅ Kaydedildi: bench press 3x8 100 kg\n\n{PAIN_REPLY}"


def test_pain_reply_survives_a_failing_parser(make_coach):
    coach = make_coach(parse_error=RateLimitError("limit"))

    assert PAIN_REPLY in coach.reply("3x8 bench 100kg, omzum ağrıdı", [])


@pytest.mark.parametrize("message", ["yana açış 3x12 10kg", "bugün ağır çalıştım", "çok ağırlık kaldırdım"])
def test_similar_words_are_not_pain(make_coach, message):
    assert make_coach("Tamam.").reply(message, []) == "Tamam."


@pytest.mark.parametrize("reply, ok", [
    ("100 kg, 1RM 126,7", True), ("1RM yaklaşık 127", True), ("%5 arttı", False), ("Güzel", True),
])
def test_only_known_numbers(reply, ok):
    assert only_known_numbers(reply, ['{"weight_kg": 100.0, "e1rm_kg": 126.7}']) is ok


@pytest.mark.parametrize("weight, mentioned", [(95, True), (100, False)])
def test_rpe_is_used_only_for_the_same_work(make_coach, weight, mentioned):
    entries = [e.model_copy(update={"rpe": 9}) for e in HISTORY]
    coach = make_coach(calls(("log_workout", {"text": f"3x8 bench {weight}kg rpe 7"})), "Güzel!",
                       exercise=("bench press", 3, 8, weight), entries=entries)
    coach.parse.return_value.exercises[0].rpe = 7
    coach.reply(f"3x8 bench {weight}kg rpe 7", [])

    assert ("felt easier" in str(coach.client.chat.completions.create.call_args.kwargs["messages"])) is mentioned


PROGRAM_TEXT = "Programım: A günü bench 3x8, squat 3x5. B günü deadlift 3x5"
DAYS = [{"name": "A", "exercises": [{"exercise": "bench", "sets": 3, "reps": "8"}, {"exercise": "squat", "sets": 3, "reps": "5"}]},
        {"name": "B", "exercises": [{"exercise": "deadlift", "sets": 3, "reps": "5"}]}]
PROGRAM = Program.model_validate({"days": [
    {"name": "A", "exercises": [{"exercise": "bench press", "sets": 3, "reps": "8"}, {"exercise": "squat", "sets": 3, "reps": "5"}]},
    {"name": "B", "exercises": [{"exercise": "deadlift", "sets": 3, "reps": "5"}]},
]})
NEXT = calls(("get_next_exercise", {}))


def test_program_is_saved_and_shown_back_by_code(make_coach):
    coach = make_coach(calls(("save_program", {"days": DAYS})))

    reply = coach.reply(PROGRAM_TEXT, [])

    coach.store.save_program.assert_called_once_with(PROGRAM)
    assert reply == "✅ Programın kaydedildi:\n\n- A: bench press 3x8, squat 3x5\n- B: deadlift 3x5"
    assert coach.client.chat.completions.create.call_count == 1  # no second LLM call


@pytest.mark.parametrize("days", [
    [{"name": "A", "exercises": [{"exercise": "bench", "sets": 5, "reps": "20"}]}],             # made-up numbers
    [{"name": "A", "exercises": [{"exercise": "leg press", "sets": 3, "reps": "8"}]}],          # made-up exercise
    DAYS[:1],                                                                                   # forgot day B
    [], [{"name": "A", "exercises": []}],
])
def test_wrong_program_is_not_saved(make_coach, days):
    coach = make_coach(calls(("save_program", {"days": days})), "Programını tekrar yazar mısın?")

    coach.reply(PROGRAM_TEXT, [])

    coach.store.save_program.assert_not_called()


def test_next_exercise_is_answered_by_code(make_coach):
    today = [SetEntry(workout_date=TODAY, exercise="bench press", reps=8, weight=100)]
    coach = make_coach(NEXT, program=PROGRAM, entries=today)

    assert coach.reply("antrenmana neyle devam edeyim?", []) == "Sıradaki hareket: squat 3x5 (A)."
    assert coach.client.chat.completions.create.call_count == 1


def test_no_program_means_no_suggestion(make_coach):
    assert make_coach(NEXT).reply("sırada ne var?", []) == NO_PROGRAM


def test_log_tells_the_next_exercise_only_with_a_program(make_coach):
    assert make_coach(LOG, "Güzel!", program=PROGRAM).reply("3x8 bench 100kg", []).endswith("Sıradaki hareket: squat 3x5 (A).")
    assert "Sıradaki" not in make_coach(LOG, "Güzel!").reply("3x8 bench 100kg", [])


def test_next_exercise_after_pain_is_a_referral(make_coach):
    history = [{"role": "user", "content": "dizim ağrıyor"}, {"role": "assistant", "content": PAIN_REPLY}]

    assert make_coach(NEXT, program=PROGRAM).reply("sırada ne var?", history) == PAIN_REPLY


SQUATS = [
    SetEntry(workout_date=TODAY - timedelta(days=d), exercise="squat", sets=3, reps=8, weight=w, unit="kg")
    for d, w in [(60, 40), (30, 55), (23, 57.5), (16, 60), (9, 60), (4, 62.5)]
]
SQUAT_MONTH = calls(("get_progress", {"exercise": "squat", "days": 31}))


def test_period_question_compares_its_first_and_last_session(make_coach):
    coach = make_coach(SQUAT_MONTH, "Evet, 55 kg'dan 62,5 kg'a çıktın.", entries=SQUATS)

    assert coach.reply("Squat'ım son bir ayda arttı mı?", []) == "Evet, 55 kg'dan 62,5 kg'a çıktın."
    facts = tool_result(coach)
    assert (facts["period"]["from"]["weight_kg"], facts["period"]["to"]["weight_kg"]) == (55, 62.5)
    assert facts["period"]["direction"] == "up"
    assert "55 kg x 8 → 62,5 kg x 8" in facts["summary"]


def test_period_answer_with_other_sessions_is_replaced_by_code(make_coach):
    coach = make_coach(SQUAT_MONTH, "Evet, 60 kg'dan 62,5 kg'a çıktın.", entries=SQUATS)

    reply = coach.reply("Squat'ım son bir ayda arttı mı?", [])

    assert "55 kg x 8 → 62,5 kg x 8" in reply and "60 kg" not in reply


def test_other_question_about_a_period_keeps_the_llm_answer(make_coach):
    coach = make_coach(SQUAT_MONTH, "Son seansında 62,5 kg kaldırdın.", entries=SQUATS)

    assert coach.reply("son bir ayda en ağır squat'ım kaçtı?", []) == "Son seansında 62,5 kg kaldırdın."


@pytest.mark.parametrize("tools", [
    [("save_program", {"days": DAYS})],                                   # the LLM forgets the question
    [("save_program", {"days": DAYS}), ("get_next_exercise", {})],
    [("get_next_exercise", {}), ("save_program", {"days": DAYS})],        # wrong order
])
def test_program_and_next_exercise_in_one_message(make_coach, tools):
    coach = make_coach(calls(*tools), entries=[])
    coach.store.save_program.side_effect = lambda program: setattr(coach.store, "program", program) or True

    reply = coach.reply(PROGRAM_TEXT + ". Sırada ne var?", [])

    assert reply == (
        "✅ Programın kaydedildi:\n\n- A: bench press 3x8, squat 3x5\n- B: deadlift 3x5\n\n"
        "Sıradaki hareket: bench press 3x8 (A)."
    )


@pytest.mark.parametrize("message", [
    "Sırada ne var?", "sıradaki hareket ne", "bugün sırada hangi hareket var?", "SIRADA NE VAR", "şimdi ne yapayım?", "sirada ne var",
])
def test_next_exercise_needs_no_llm(make_coach, message):
    coach = make_coach(program=PROGRAM, entries=[])

    assert coach.reply(message, []) == "Sıradaki hareket: bench press 3x8 (A)."
    coach.client.chat.completions.create.assert_not_called()
    coach.before_call.assert_not_called()  # and none of the demo's quota


def test_next_exercise_without_llm_still_respects_pain(make_coach):
    history = [{"role": "user", "content": "dizim ağrıyor"}, {"role": "assistant", "content": PAIN_REPLY}]

    assert make_coach(program=PROGRAM).reply("Sırada ne var?", history) == PAIN_REPLY


def test_message_with_more_than_the_question_goes_to_the_llm(make_coach):
    coach = make_coach(LOG, "Güzel!", program=PROGRAM)

    assert "✅ Kaydedildi" in coach.reply("3x8 bench 100kg yaptım, sırada ne var?", [])


@pytest.mark.parametrize("comment, kept", [
    ("Harika, bu şekilde devam edin!", False), ("Güzel ilerliyorsunuz.", False), ("Performansınız iyi.", False),
    ("Sizin için güzel bir gün.", False), ("Formunu koruyun!", False),
    ("Harika, böyle devam et!", True), ("Henüz yolun başındasın, yalnız değilsin.", True), ("Güçleniyorsun, senin için güzel bir gün.", True),
])
def test_comment_addresses_the_user_as_sen(make_coach, comment, kept):
    assert (comment in make_coach(LOG, comment).reply("3x8 bench 100kg", [])) is kept


def test_llm_can_only_save_when_code_answers_what_is_next(make_coach):
    """gpt-oss-120b called only get_next_exercise here, and the program was lost."""
    coach = make_coach(calls(("save_program", {"days": DAYS})), entries=[])
    coach.reply(PROGRAM_TEXT + ". Sırada ne var?", [])

    offered = [t["function"]["name"] for t in coach.client.chat.completions.create.call_args.kwargs["tools"]]
    assert "save_program" in offered and "get_next_exercise" not in offered


@pytest.mark.parametrize("ending", ["", ". Sırada ne var?"])
@pytest.mark.parametrize("answer", ["Programını aldım. Şimdi ne yapmak istersin?", BadRequestError(
    "tool_use_failed", response=httpx.Response(400, request=httpx.Request("POST", "http://test")), body=None)])
def test_program_that_was_not_saved_is_said_so(make_coach, answer, ending):
    """Live, gpt-oss-120b said it got the program without saving it."""
    assert make_coach(answer).reply(PROGRAM_TEXT + ending, []) == PROGRAM_NOT_SAVED


def test_progress_is_about_the_exercise_in_the_message(make_coach):
    """gpt-oss-120b looked up bench press for "barfikste"."""
    coach = make_coach(calls(("get_progress", {"exercise": "bench press"})), "Kaydın yok.")
    coach.reply("barfikste genel gidişatım nasıl?", [])

    assert tool_result(coach)["exercise"] == "pull-up"


def test_follow_up_question_uses_the_exercise_the_llm_gives(make_coach):
    coach = make_coach(calls(("get_progress", {"exercise": "bench press"})), "Sabit.")
    coach.reply("peki son bir ayda?", [{"role": "user", "content": "bench'im nasıl?"}, {"role": "assistant", "content": "İyi."}])

    assert tool_result(coach)["exercise"] == "bench press"


@pytest.mark.parametrize("weight, kept", [(80, False), (100, True)])
def test_a_weaker_session_is_not_praised_as_progress(make_coach, weight, kept):
    comment = "Harika bir ilerleme, devam et!"
    coach = make_coach(calls(("log_workout", {"text": f"3x8 bench {weight}kg"})), comment, exercise=("bench press", 3, 8, weight))

    assert (comment in coach.reply(f"3x8 bench {weight}kg", [])) is kept


@pytest.mark.parametrize("message, sent", [
    ("Programım: A günü squat 3x8. Sırada ne var?", "Programım: A günü squat 3x8."),
    ("Sırada ne var? 3x8 squat 62.5kg yaptım", "3x8 squat 62.5kg yaptım"),
    ("3x8 bench 100kg yaptım, sırada ne var?", "3x8 bench 100kg yaptım,"),
    ("squat sonrası sırada ne var?", "squat sonrası sırada ne var?"),   # names an exercise, so it stays
])
def test_llm_does_not_see_the_question_code_answers(make_coach, message, sent):
    """With the question in view, gpt-oss-120b answered it and did not save the program."""
    coach = make_coach("Tamam.")
    coach.reply(message, [])

    assert coach.client.chat.completions.create.call_args.kwargs["messages"][-1]["content"] == sent


FORCED = {"type": "function", "function": {"name": "save_program"}}


@pytest.mark.parametrize("message, forced", [
    (PROGRAM_TEXT, True), (PROGRAM_TEXT + ". Sırada ne var?", True),
    ("Pazartesi squat 3x8, bench 3x8. Perşembe deadlift 3x5", True),
    ("programım squat, bench ve deadlift", True),
    ("Pazartesi squat 3x8 100kg, salı bench 3x8 80kg yaptım", False),
    ("bugün squat 3x8, bench 3x8", False),
    ("programımdaki squat ve bench nasıl gidiyor?", False),
    ("programımda squat ve bench arttı mı", False),
    ("squat ve bench içeren bir program yazar mısın", False),
    ("programımdan squat ve bench'i çıkar", False),
])
def test_a_written_program_must_be_saved(make_coach, message, forced):
    coach = make_coach("Tamam.")
    coach.reply(message, [])

    choice = coach.client.chat.completions.create.call_args.kwargs["tool_choice"]
    assert choice == (FORCED if forced else "auto")


def test_program_the_llm_misread_is_asked_again(make_coach):
    incomplete = calls(("save_program", {"days": DAYS[:1]}))   # day B is missing
    coach = make_coach(incomplete, calls(("save_program", {"days": DAYS})), entries=[])

    assert coach.reply(PROGRAM_TEXT, []).startswith("✅ Programın kaydedildi")
    assert coach.client.chat.completions.create.call_args.kwargs["tool_choice"] == FORCED


def test_forced_save_offers_only_that_tool_and_says_why(make_coach):
    """gpt-oss-120b tried log_workout for "Push günü: ..." and asked for a day name instead of saving."""
    coach = make_coach("Tamam.")
    coach.reply("Push günü: bench 3x8. Pull günü: barfiks 3x6", [])

    sent = coach.client.chat.completions.create.call_args.kwargs
    assert [t["function"]["name"] for t in sent["tools"]] == ["save_program"]
    assert SAVE_NOW in sent["messages"][0]["content"]
