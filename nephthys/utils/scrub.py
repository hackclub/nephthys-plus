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
