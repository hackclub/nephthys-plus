# Removes anything identifying from a message before it is turned into features,
# both when training the local classifiers and when using them, so the two match.
import re

_SLACK_MENTION = re.compile(r"<[@#!][^>]*>")
_SLACK_LINK = re.compile(r"<https?://[^>]*>")
_URL = re.compile(r"https?://\S+|www\.\S+")
_EMAIL = re.compile(r"\S+@\S+\.\S+")
_ID = re.compile(r"\b(?=[a-z0-9_-]*\d)[a-z0-9_-]{6,}\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d+")


def scrub(text: str) -> str:
    """Lowercase text with mentions, links, emails, IDs and numbers replaced by
    placeholders."""
    text = _SLACK_LINK.sub(" url ", text)
    text = _SLACK_MENTION.sub(" user ", text)
    text = _URL.sub(" url ", text)
    text = _EMAIL.sub(" email ", text)
    text = _ID.sub(" id ", text)
    text = _NUMBER.sub(" num ", text)
    return " ".join(text.lower().split())


# Real four-letter words that are one letter short of another word the models know
REAL_SHORT_WORDS = {
    "quit",
    "mail",
    "pint",
    "pain",
    "lock",
    "bank",
    "form",
    "flag",
    "ping",
}


def vocab_words(tfidf, extra=()) -> list[str]:
    """The plain words a fitted TF-IDF union knows, plus any extra known terms
    (words worth fixing typos to)."""
    words: set[str] = {w for w in extra if w.isalpha() and len(w) >= 4}
    for _, part in tfidf.transformer_list:
        if getattr(part, "analyzer", None) == "word":
            words |= {w for w in part.vocabulary_ if w.isalpha() and len(w) >= 4}
    return sorted(words)


def _distance(a: str, b: str) -> int:
    """Edit distance counting a swap of two neighbouring letters as one edit."""
    prev2: list[int] | None = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (
                prev2 is not None
                and i > 1
                and j > 1
                and a[i - 1] == b[j - 2]
                and a[i - 2] == b[j - 1]
            ):
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def correct_typos(text: str, words: list[str]) -> str:
    """Replace words the model has never seen with the closest word it knows, so
    "frfaud" is read as "fraud". A word may be one edit away (two if it has eight
    letters or more), where a swapped pair of letters counts as one edit, and must
    start with the same letter. Four-letter words are only fixed when a single
    letter is missing ("frud" is "fraud")."""
    known = set(words)
    out = []
    for token in text.split():
        core = token.strip(".,!?;:()\"'")
        if (
            len(core) >= 4
            and core.isalpha()
            and core not in known
            and core not in REAL_SHORT_WORDS
        ):
            limit = 2 if len(core) >= 8 else 1
            pool = [
                w for w in words if w[0] == core[0] and abs(len(w) - len(core)) <= limit
            ]
            if len(core) == 4:
                pool = [w for w in pool if len(w) == 5]
            scored = sorted((_distance(core, w), w) for w in pool)
            if scored and scored[0][0] <= limit:
                # Ties: the first alphabetically, but a lone best match only
                token = token.replace(core, scored[0][1])
        out.append(token)
    return " ".join(out)
