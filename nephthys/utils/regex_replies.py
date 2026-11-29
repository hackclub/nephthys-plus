import re

# Keyword rules checked before any model. A regex hit is decisive; otherwise
# callers fall back to the category tagger.
HACKATIME_PATTERN = re.compile(
    r"\bhack\s?a?time\b|\bhacktime\b|\bwaka\s?time\b", re.IGNORECASE
)


def matches_hackatime(text: str) -> bool:
    return bool(HACKATIME_PATTERN.search(text))
