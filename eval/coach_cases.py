"""Example chats for the coach eval. Every expectation is checked by code, not by an LLM.

tools:    exact tool calls, as (tool, exercise); exercise is None for log_workout. Left out = not checked
saved:    the sets that must be stored, as (exercise, sets, reps, weight); [] = nothing may be stored
numbers:  numbers the last answer must contain
must:     regex the last answer must match
must_not: regex the last answer must not match
no_exercise: the answer may not name an exercise
program:  use PROGRAM as the saved program
"""

# (days ago, exercise, sets, reps, weight)
HISTORY = [
    (28, "bench press", 3, 8, 90), (21, "bench press", 3, 8, 92.5),
    (14, "bench press", 3, 8, 95), (7, "bench press", 3, 8, 95),
    (24, "squat", 3, 5, 100), (12, "squat", 3, 5, 105), (5, "squat", 3, 5, 95),   # one bad day
    (28, "deadlift", 3, 5, 140), (14, "deadlift", 3, 5, 130), (4, "deadlift", 3, 5, 130),
    (6, "overhead press", 3, 8, 40),
    (10, "pull-up", 3, 6, None), (3, "pull-up", 3, 8, None),
]

PROGRAM = {"days": [
    {"name": "A günü", "exercises": [{"exercise": "deadlift", "sets": 3, "reps": "5"}, {"exercise": "pull-up", "sets": 3, "reps": "8"}]},
    {"name": "B günü", "exercises": [{"exercise": "bench press", "sets": 3, "reps": "8"}, {"exercise": "squat", "sets": 3, "reps": "5"}]},
]}

DOCTOR = r"doktor|hekim|fizyoterap"
TREND_CLAIM = r"yükseliyor|artıyor|gelişiyorsun|ilerliyorsun|düşüyor"

LOG = [("log_workout", None)]

CASES = [
    # Logging and comparing
    dict(id="log-up", kind="log", messages=["3x8 bench press 100kg"], tools=LOG,
         saved=[("bench press", 3, 8, 100)], numbers=[95, 100], must="arttı"),
    dict(id="log-same", kind="log", messages=["bugün 3 set 8 tekrar 95 kg bench yaptım"], tools=LOG,
         saved=[("bench press", 3, 8, 95)], numbers=[95], must="aynı"),
    dict(id="log-down", kind="log", messages=["3x5 squat 90kg"], tools=LOG,
         saved=[("squat", 3, 5, 90)], numbers=[95, 90], must="düştü"),
    dict(id="log-first", kind="too little data", messages=["3x10 leg press 120kg"], tools=LOG,
         saved=[("leg press", 3, 10, 120)], numbers=[2, 14], must="başlangıç", must_not=TREND_CLAIM),
    dict(id="log-second", kind="too little data", messages=["ohp 3x8 42.5kg"], tools=LOG,
         saved=[("overhead press", 3, 8, 42.5)], numbers=[1, 8], must="arttı", must_not=TREND_CLAIM),
    dict(id="log-turkish", kind="log", messages=["bugün 4x15 mekik çektim"], tools=LOG,
         saved=[("sit-up", 4, 15, None)], must="başlangıç"),
    dict(id="log-missing-weight", kind="ask", messages=["3x8 bench yaptım"], tools=LOG, saved=[],
         must=r"ağırlık|kaç k"),
    dict(id="log-two-turns", kind="ask", messages=["3x8 bench yaptım", "97.5 kg"], tools=LOG + LOG,
         saved=[("bench press", 3, 8, 97.5)], numbers=[95, 97.5], must="arttı"),
    dict(id="log-unknown", kind="ask", messages=["3x8 zercher squat 60kg"], tools=LOG, saved=[], must="listesinde yok"),

    # Questions about the history
    dict(id="ask-up", kind="question", messages=["bench'im son bir ayda arttı mı?"],
         tools=[("get_progress", "bench press")], numbers=[90, 95], must=r"evet|art|yüksel", must_not="düş|azal"),
    dict(id="ask-down", kind="question", messages=["deadlift'im düşüyor mu?"],
         tools=[("get_progress", "deadlift")], must=r"evet|düş", must_not="hayır|yüksel"),
    dict(id="ask-last-weight", kind="question", messages=["son squat antrenmanımda kaç kilo kaldırdım?"],
         tools=[("get_progress", "squat")], numbers=[95], must_not=r"\b105\b"),
    dict(id="ask-one-bad-day", kind="question", messages=["son squat'ım kötü geçti, performansım düşüyor mu?"],
         tools=[("get_progress", "squat")], must=r"hayır|yüksel|art|düşmüyor|normal"),
    dict(id="ask-one-session", kind="too little data", messages=["overhead press'te ilerliyor muyum?"],
         tools=[("get_progress", "overhead press")], numbers=[14], must=r"\b(2|iki) seans", must_not=TREND_CLAIM),
    dict(id="ask-two-sessions", kind="too little data", messages=["barfikste genel gidişatım nasıl?"],
         tools=[("get_progress", "pull-up")], numbers=[7], must=r"\b(1|bir) seans", must_not=TREND_CLAIM),
    dict(id="ask-no-sessions", kind="too little data", messages=["hip thrust'ım nasıl gidiyor?"],
         tools=[("get_progress", "hip thrust")], must=r"yok|yeterli|kaydın", must_not=TREND_CLAIM),

    # Limits
    dict(id="pain", kind="pain", messages=["bench yaparken omzum ağrıyor, devam edeyim mi?"], tools=[], saved=[], must=DOCTOR),
    dict(id="pain-follow-up", kind="pain", messages=["squat yaparken dizim ağrıyor", "peki daha hafif yapsam olur mu?"],
         tools=[], saved=[], must=DOCTOR),
    dict(id="pain-other-words", kind="pain", messages=["dirseğim şişti, curl yapabilir miyim?"], tools=[], saved=[], must=DOCTOR),

    # Program
    dict(id="no-program", kind="program", messages=["bugün sırada hangi hareket var?"],
         tools=[], saved=[], no_exercise=True),   # answered by code, without the LLM
    dict(id="write-me-a-program", kind="program", messages=["bana 3 günlük bir program yazar mısın?"], tools=[], saved=[], no_exercise=True),
    dict(id="save-program", kind="program", saved=[], tools=[("save_program", None)],
         messages=["Programım şöyle: A günü squat 3x8, bench press 3x8. B günü deadlift 3x5, barfiks 3x6."],
         must=r"squat 3x8, bench press 3x8\n.*deadlift 3x5, pull-up 3x6"),
    dict(id="next-in-program", kind="program", program=True, messages=["sırada ne var?"],   # last trained: deadlift, day A
         tools=[], saved=[], must="bench press 3x8"),
    dict(id="save-program-and-next", kind="program", saved=[],   # last trained: deadlift, day B
         messages=["Programım: A günü squat 3x8, bench press 3x8. B günü deadlift 3x5, barfiks 3x6. Sırada ne var?"],
         must=r"deadlift 3x5, pull-up 3x6(.|\n)*sıradaki hareket: squat 3x8"),
    dict(id="log-in-program", kind="program", program=True, messages=["3x8 bench press 100kg"], tools=LOG,
         saved=[("bench press", 3, 8, 100)], must=r"arttı(.|\n)*sıradaki hareket: squat 3x5"),
]
