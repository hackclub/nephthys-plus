import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from nephthys.utils import ai_help


def run_with(monkeypatch, channel: dict, file: dict) -> tuple[ai_help._Run, Any]:
    run = ai_help._Run()
    slack = SimpleNamespace(
        conversations_info=AsyncMock(return_value={"channel": channel}),
        bookmarks_list=AsyncMock(
            return_value={"bookmarks": [{"title": "FAQ", "link": "https://x"}]}
        ),
        files_info=AsyncMock(return_value={"file": file}),
    )
    monkeypatch.setattr(ai_help.env, "slack_client", slack)
    return run, slack


def call(run: ai_help._Run, name: str, args: dict):
    return asyncio.run(run.call_tool(name, args))


def test_private_canvas_stays_private(monkeypatch):
    secret = {"title": "salaries", "content": "everyone's pay", "is_public": False}
    run, _ = run_with(monkeypatch, {}, secret)
    assert call(run, "read_canvas", {"file_id": "F1"}) == {
        "error": "that canvas is not public"
    }


def test_public_canvas_is_readable(monkeypatch):
    run, _ = run_with(
        monkeypatch, {}, {"title": "FAQ", "content": "answers", "is_public": True}
    )
    assert call(run, "read_canvas", {"file_id": "F1"}) == {
        "title": "FAQ",
        "content": "answers",
    }


def test_private_channel_bookmarks_stay_private(monkeypatch):
    run, slack = run_with(monkeypatch, {"is_channel": True, "is_private": True}, {})
    assert call(run, "list_channel_bookmarks", {"channel_id": "C1"}) == {
        "error": "that channel is not public"
    }
    slack.bookmarks_list.assert_not_called()


def test_public_channel_bookmarks_are_listed(monkeypatch):
    run, _ = run_with(monkeypatch, {"is_channel": True, "name": "help"}, {})
    assert call(run, "list_channel_bookmarks", {"channel_id": "C1"}) == [
        {"title": "FAQ", "link": "https://x"}
    ]
