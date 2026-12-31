"""The fixed exercise list. Different names of one exercise map to one name,
so its history is not split."""
import re
from difflib import SequenceMatcher, get_close_matches

# standard name -> other names, English and Turkish
EXERCISES = {
    "bench press": ["bench", "flat bench", "flat bench press", "barbell bench press", "bb bench press", "göğüs press"],
    "incline bench press": ["incline bench", "incline press", "incline barbell press", "incline barbell bench press"],
    "dumbbell press": ["db press", "db bench press", "dumbbell bench press", "flat db press", "dumbbell chest press"],
    "incline dumbbell press": ["incline db press", "incline dumbbell bench press", "incline db bench press"],
    "chest press": ["machine chest press", "chest press machine"],
    "pec fly": ["chest fly", "pec deck", "cable fly", "dumbbell fly", "db fly", "fly", "machine fly", "pec dec"],
    "dip": ["chest dip", "triceps dip", "tricep dip", "parallel bar dip", "paralel bar"],
    "push-up": ["pushup", "press up", "şınav"],
    "overhead press": ["ohp", "military press", "barbell shoulder press", "standing press", "strict press"],
    "shoulder press": ["shd press", "db shoulder press", "dumbbell shoulder press", "machine shoulder press",
                       "seated shoulder press", "omuz press"],
    "lateral raise": ["lateral", "side raise", "side lateral raise", "db lateral raise", "dumbbell lateral raise",
                      "cable lateral raise", "yana açış"],
    "rear delt fly": ["rear delt", "reverse fly", "reverse pec deck", "rear delt raise"],
    "face pull": ["cable face pull"],
    "shrug": ["db shrug", "dumbbell shrug", "barbell shrug"],
    "triceps pushdown": ["tricep pushdown", "pushdown", "cable pushdown", "rope pushdown", "triceps rope pushdown"],
    "triceps extension": ["tricep extension", "overhead triceps extension", "overhead tricep extension"],
    "skull crusher": ["lying triceps extension", "lying tricep extension"],
    "biceps curl": ["bicep curl", "curl", "db curl", "dumbbell curl", "barbell curl", "bb curl", "ez bar curl"],
    "hammer curl": ["hammer", "db hammer curl", "dumbbell hammer curl"],
    "seated hammer curl": ["seated hammer"],
    "preacher curl": ["scott curl"],
    "bayesian curl": ["bayesian cable curl", "bayesian"],
    "single arm bayesian curl": ["one arm bayesian curl", "bayesian curl tek kol", "tek kol bayesian curl"],
    "lat pulldown": ["latt pulldown", "lat pull down", "lat pull", "pulldown"],
    "wide grip lat pulldown": ["wide grip latt pulldown", "wide lat pulldown", "wide grip pulldown", "wide grip lat pull"],
    "narrow grip lat pulldown": ["narrow lat pulldown", "lat pulldown narrow", "latt pulldown narrow",
                                 "narrow grip pulldown", "close grip lat pulldown", "close grip pulldown",
                                 "lat pulldown narrow grip"],
    "pull-up": ["pullup", "barfiks", "wide grip pull up"],
    "chin-up": ["chinup", "ters barfiks"],
    "barbell row": ["bb row", "bent over row", "bent over barbell row"],
    "dumbbell row": ["db row", "one arm dumbbell row", "single arm dumbbell row", "one arm db row"],
    "t-bar row": ["t bar", "tbar row"],
    "seated cable row": ["cable row", "seated row", "low row"],
    "squat": ["back squat", "barbell squat", "bb squat", "çömelme"],
    "front squat": ["barbell front squat"],
    "hex squat": ["hex bar squat", "trap bar squat"],
    "hack squat": ["machine hack squat"],
    "goblet squat": ["db goblet squat", "dumbbell goblet squat"],
    "bulgarian split squat": ["bulgarian squat", "split squat"],
    "leg press": ["bacak press", "machine leg press"],
    "lunge": ["walking lunge", "db lunge", "dumbbell lunge"],
    "leg extension": ["leg ext", "quad extension"],
    "leg curl": ["hamstring curl", "lying leg curl", "seated leg curl"],
    "calf raise": ["standing calf raise", "seated calf raise", "calf", "kalf", "kalf raise"],
    "hip thrust": ["barbell hip thrust", "glute bridge"],
    "deadlift": ["conventional deadlift", "barbell deadlift", "dead lift", "dl"],
    "sumo deadlift": ["sumo dl"],
    "romanian deadlift": ["rdl", "stiff leg deadlift"],
    "sit-up": ["situp", "mekik"],
    "crunch": ["ab crunch", "cable crunch"],
    "leg raise": ["hanging leg raise", "lying leg raise", "bacak kaldırma"],
}

# No weight means the lifter's own body, not a missing number
BODYWEIGHT = {"push-up", "dip", "pull-up", "chin-up", "sit-up", "crunch", "leg raise"}


class UnknownExerciseError(ValueError):
    """The user named an exercise that is not on the list. Nothing was saved."""

    def __init__(self, name: str, suggestions: list[str]):
        super().__init__(f"unknown exercise: {name}")
        self.name = name
        self.suggestions = suggestions


_FOLD = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iissgguuoocc")


def clean(text: str) -> str:
    """Lowercase words separated by single spaces, without Turkish accents or a plural s."""
    words = re.findall(r"[^\W\d_]+", text.translate(_FOLD).lower())
    keep_s = ("triceps", "biceps")
    return " ".join(w[:-1] if w.endswith("s") and not w.endswith("ss") and w not in keep_s else w for w in words)


_LOOKUP = {clean(alias): name for name, aliases in EXERCISES.items() for alias in [name, *aliases]}
# The same words in another order are the same exercise: "lat pulldown wide grip"
_BY_WORDS = {frozenset(alias.split()): name for alias, name in _LOOKUP.items()}


def match_exercise(name: str) -> str | None:
    """The standard name, or None when the exercise is not on the list."""
    cleaned = clean(name)
    return _LOOKUP.get(cleaned) or _BY_WORDS.get(frozenset(cleaned.split()))


def suggest(name: str) -> list[str]:
    close = get_close_matches(clean(name), _LOOKUP, n=5, cutoff=0.6)
    return list(dict.fromkeys(_LOOKUP[c] for c in close))[:3]


_ALIAS_WORDS = {word for alias in _LOOKUP for word in alias.split()}


def _without_suffix(word: str) -> str:
    """"barfikste" -> "barfiks": a word of an exercise name plus a short Turkish ending."""
    if word in _ALIAS_WORDS:
        return word
    stems = [word[:n] for n in range(len(word) - 1, max(3, len(word) - 6), -1)]
    return next((stem for stem in stems if stem in _ALIAS_WORDS), word)


def find_in_text(text: str) -> list[str]:
    """Exercises written in the text. The longest name wins: 'front squat' is not also 'squat'."""
    rest = f" {' '.join(map(_without_suffix, clean(text).split()))} "
    found = []
    for alias in sorted(_LOOKUP, key=len, reverse=True):
        if f" {alias} " in rest:
            rest = rest.replace(f" {alias} ", " | ")
            found.append(_LOOKUP[alias])
    return list(dict.fromkeys(found))


def _word_in(word: str, text: str) -> bool:
    """Small typos allowed ('swuat')."""
    return any(SequenceMatcher(None, word, other).ratio() >= 0.75 for other in clean(text).split())


def _comes_from(name: str, text: str) -> bool:
    """Whether at least one word of the name is in the text."""
    return any(_word_in(word, text) for word in clean(name).split())


def is_written(name: str, text: str) -> bool:
    """Whether every word of the name is in the text."""
    return all(_word_in(word, text) for word in clean(name).split())


def resolve_names(names: list[str], text: str) -> list[str]:
    """Standard names for the names the LLM returned, checked against what the user wrote.
    The LLM can invent an exercise for a word it does not know ("mekik" -> "leg press",
    failure A1) or drop a word ("front squat" -> "squat"). In both cases the text decides.
    Raises UnknownExerciseError when neither gives an exercise on the list."""
    in_text = find_in_text(text)
    matched = [match_exercise(name) for name in names]
    unclaimed = [exercise for exercise in in_text if exercise not in matched]

    resolved = []
    for name, known in zip(names, matched):
        if known not in in_text:
            from_text = _comes_from(name, text)
            more_specific = [e for e in unclaimed if known and set(known.split()) < set(e.split())]
            if len(more_specific) == 1:
                known = more_specific[0]
            elif not from_text:
                known = unclaimed[0] if len(unclaimed) == 1 else None
        if known is None:
            raise UnknownExerciseError(name, suggest(name))
        resolved.append(known)
    return resolved
