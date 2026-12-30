import csv

import pytest

from exercises import EXERCISES, UnknownExerciseError, clean, find_in_text, match_exercise, resolve_names


@pytest.mark.parametrize("name, expected", [
    ("bench", "bench press"), ("Bench Press", "bench press"), ("bench-press", "bench press"),
    ("mekik", "sit-up"), ("Barfiks", "pull-up"), ("ŞINAV", "push-up"), ("sinav", "push-up"),
    ("pull ups", "pull-up"), ("dips", "dip"), ("lat pulldown wide grip", "wide grip lat pulldown"),
    ("zercher squat", None), ("", None),
])
def test_match_exercise(name, expected):
    assert match_exercise(name) == expected


def test_no_alias_belongs_to_two_exercises():
    aliases = [clean(a) for name, others in EXERCISES.items() for a in {clean(name), *map(clean, others)}]
    assert len(aliases) == len(set(aliases))


def test_every_exercise_in_the_eval_set_is_on_the_list():
    with open("eval/dataset.csv", encoding="utf-8", newline="") as f:
        names = {row["exercise"] for row in csv.DictReader(f)}
    assert [n for n in names if match_exercise(n) is None] == []


def test_find_in_text_prefers_the_longest_name():
    assert find_in_text("3x8 front squat 60kg, sonra mekik") == ["front squat", "sit-up"]


@pytest.mark.parametrize("names, text, expected", [
    (["bench"], "3x8 bench 100kg", ["bench press"]),
    (["leg press"], "bugün 4x8 mekik çektim", ["sit-up"]),               # invented by the LLM (A1)
    (["squat"], "front squat 3x8", ["front squat"]),                      # word dropped by the LLM
    (["hex squat"], "hex swuat 60x8", ["hex squat"]),                     # typo fixed by the LLM
    (["leg press", "squat"], "mekik 4x8, squat 3x8", ["sit-up", "squat"]),
    (["lat pulldown", "lat pulldown"], "lat pulldown 80x8 85x6", ["lat pulldown", "lat pulldown"]),
])
def test_resolve_names(names, text, expected):
    assert resolve_names(names, text) == expected


@pytest.mark.parametrize("name, text", [
    ("zercher squat", "zercher squat 3x8"),  # must not become a plain squat
    ("leg press", "3x8 patates 60kg"),       # invented, and the text has no known exercise
])
def test_resolve_names_rejects_unknown_exercises(name, text):
    with pytest.raises(UnknownExerciseError):
        resolve_names([name], text)


def test_unknown_exercise_suggests_close_names():
    with pytest.raises(UnknownExerciseError) as error:
        resolve_names(["zercher squat"], "zercher squat 3x8")
    assert "squat" in error.value.suggestions


@pytest.mark.parametrize("text, expected", [
    ("barfikste nasılım", ["pull-up"]), ("squatta düştüm mü", ["squat"]), ("bench pressi yaptım", ["bench press"]),
    ("front squatta", ["front squat"]), ("genel gidişatım nasıl", []), ("bacaklarım yoruldu", []),
])
def test_find_in_text_allows_turkish_suffixes(text, expected):
    assert find_in_text(text) == expected
