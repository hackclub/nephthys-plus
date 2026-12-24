import asyncio
from types import SimpleNamespace
from typing import Any
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest

from nephthys.actions import ask_ai as module


def run(monkeypatch, text, past_tickets=5, minimum=4, extra=None):
    ask = AsyncMock()
    count = MagicMock()
    count.return_value.where = AsyncMock(return_value=past_tickets)
    monkeypatch.setattr(module, "ask_ai", ask)
    monkeypatch.setattr(module.Ticket, "count", count)
    monkeypatch.setattr(module, "ai_available", AsyncMock(return_value=True))
    monkeypatch.setattr(module.env, "ai_help_min_tickets", minimum)
    monkeypatch.setattr(module, "_bot_user_id", "UBOT")
    event = {
        "channel": "C1",
        "thread_ts": "1.0",
        "user": "U1",
        "team": "T1",
        "text": text,
        **(extra or {}),
    }
    ticket = SimpleNamespace(id=9, opened_by=SimpleNamespace(id=1))
    asyncio.run(module.ask_ai_on_mention(event, cast(Any, ticket), AsyncMock()))
    return ask


@pytest.mark.parametrize(
    "extra",
    [{"action_token": "act"}, {"assistant_thread": {"action_token": "act"}}],
)
def test_mention_passes_the_action_token(monkeypatch, extra):
    ask = run(monkeypatch, "<@UBOT> help", extra=extra)
    assert ask.call_args.kwargs["action_token"] == "act"


@pytest.mark.parametrize(
    "text,past_tickets,minimum",
    [("help", 5, 4), ("<@UOTHER> help", 5, 4), ("<@UBOT>", 1, 4), ("<@UBOT>", 5, -1)],
)
def test_mention_is_ignored(monkeypatch, text, past_tickets, minimum):
    ask = run(monkeypatch, text, past_tickets=past_tickets, minimum=minimum)
    ask.assert_not_called()
