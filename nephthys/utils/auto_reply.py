import re

# Help questions about finding a Slack ID (or user/member ID), which helpers
# answer over and over. A post matches when, within one sentence:
#   - "slack" and an "id" token appear, in either order, at most 40 characters
#     apart; or
#   - "find" appears near "slack" and then an "id" token; or
#   - "slack id" appears as a phrase; or
#   - "where/what/how" is followed closely by "user id" or "member id".
# An "id" token preceded by "Ray" is ignored, so Cloudflare "Ray ID" text
# does not count.
_ID = r"(?<!ray )\bids?\b"
_GAP = r"[^.?!\n]{0,40}"

SLACK_ID_PATTERNS = [
    re.compile(rf"\bslack\b{_GAP}{_ID}|{_ID}{_GAP}\bslack\b", re.IGNORECASE),
    re.compile(
        rf"\bfind(?:ing)?\b{_GAP}\bslack\b{_GAP}{_ID}"
        rf"|{_ID}{_GAP}\bslack\b{_GAP}\bfind(?:ing)?\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bslack\s?ids?\b", re.IGNORECASE),
    re.compile(
        r"\b(?:where|what|how)\b[^.?!\n]{0,40}\b(?:user|member)\s?id\b",
        re.IGNORECASE,
    ),
]


def matches_slack_id_question(text: str) -> bool:
    """Whether a help question is asking how to find a Slack ID."""
    return any(pattern.search(text) for pattern in SLACK_ID_PATTERNS)
