import logging
import time
from collections import Counter

from nephthys.database.tables import DecisionVote
from nephthys.database.tables import User
from nephthys.utils.env import env

BACKENDS = ("local", "jev")
_CACHE_SECONDS = 30
_cached: tuple[float, str] | None = None


def decide(votes: list[str], default: str) -> str:
    """The backend with the most votes. No votes or a tie keeps the default."""
    counts = Counter(v for v in votes if v in BACKENDS)
    if not counts:
        return default
    top = counts.most_common()
    if len(top) > 1 and top[0][1] == top[1][1]:
        return default
    return top[0][0]


async def vote_counts() -> Counter[str]:
    return Counter(v.backend for v in await DecisionVote.objects())


async def get_decision_backend() -> str:
    """The active backend, voted on in the App Home. Falls back to the
    DECISION_BACKEND env var if there are no votes, a tie, or the lookup fails."""
    global _cached
    now = time.monotonic()
    if _cached and now - _cached[0] < _CACHE_SECONDS:
        return _cached[1]
    default = env.decision_backend if env.decision_backend in BACKENDS else "local"
    try:
        backend = decide([v.backend for v in await DecisionVote.objects()], default)
    except Exception as e:
        logging.error(f"Failed to read decision votes: {e!r}")
        return default
    _cached = (now, backend)
    return backend


async def cast_vote(slack_id: str, backend: str) -> bool:
    """Record a helper's vote. Returns False if they may not vote."""
    global _cached
    if backend not in BACKENDS:
        return False
    user = await User.objects().where(User.slack_id == slack_id).first()
    if not user or not (user.helper or user.admin):
        return False
    await DecisionVote.insert(
        DecisionVote(voter=slack_id, backend=backend)
    ).on_conflict(
        target=DecisionVote.voter,
        action="DO UPDATE",
        values=[DecisionVote.backend],
    )
    _cached = None
    return True


async def my_vote(slack_id: str) -> str | None:
    row = await DecisionVote.objects().where(DecisionVote.voter == slack_id).first()
    return row.backend if row else None
