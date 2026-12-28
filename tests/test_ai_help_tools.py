import asyncio
from types import SimpleNamespace
from typing import Any
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from slack_sdk.errors import SlackApiError

from nephthys.utils import ai_help
from nephthys.utils.env import env


@pytest.fixture(autouse=True, params=[None, "xoxp-test"])
def selected_token(monkeypatch, request):
    monkeypatch.setattr(env, "slack_user_token", request.param)
    monkeypatch.setattr(env, "slack_bot_token", "xoxb-test")
    return request.param or "xoxb-test"


def run_with(monkeypatch, channel: dict, file: dict) -> tuple[ai_help._Run, Any]:
    slack = SimpleNamespace(
        conversations_info=AsyncMock(return_value={"channel": channel}),
        conversations_replies=AsyncMock(
            return_value={"messages": [{"ts": "123.456", "text": "Press Ship."}]}
        ),
        bookmarks_list=AsyncMock(
            return_value={"bookmarks": [{"title": "FAQ", "link": "https://x"}]}
        ),
        files_info=AsyncMock(return_value={"file": file}),
        api_call=AsyncMock(return_value={"results": {"messages": []}}),
    )
    monkeypatch.setattr(ai_help, "AsyncWebClient", MagicMock(return_value=slack))
    run = ai_help._Run()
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


def test_canvas_api_and_download_use_selected_token(monkeypatch, selected_token):
    run, _ = run_with(
        monkeypatch,
        {},
        {
            "title": "FAQ",
            "is_public": True,
            "url_private_download": "https://files.test/faq",
        },
    )
    download = AsyncMock(return_value="Press Ship.")
    monkeypatch.setattr(ai_help, "_fetch_text", download)

    assert call(run, "read_canvas", {"file_id": "F1"}) == {
        "title": "FAQ",
        "content": "Press Ship.",
    }
    cast(MagicMock, ai_help.AsyncWebClient).assert_called_once_with(
        token=selected_token
    )
    download.assert_awaited_once_with(
        "https://files.test/faq", {"Authorization": f"Bearer {selected_token}"}
    )


def test_public_thread_is_readable(monkeypatch):
    run, _ = run_with(monkeypatch, {"is_channel": True, "name": "help"}, {})
    result = call(run, "read_thread", {"channel_id": "C1", "thread_ts": "123.456"})
    assert [message["text"] for message in result] == ["Press Ship."]


def test_private_thread_stays_private(monkeypatch):
    run, slack = run_with(monkeypatch, {"is_channel": True, "is_private": True}, {})
    assert call(run, "read_thread", {"channel_id": "C1", "thread_ts": "123.456"}) == {
        "error": "that channel is not public"
    }
    slack.conversations_replies.assert_not_called()


def test_search_requires_user_token_in_button_flow(monkeypatch, selected_token):
    run, slack = run_with(monkeypatch, {}, {})
    result = call(run, "search_messages", {"query": "shipping deadline"})
    if selected_token == "xoxb-test":
        assert "search is unavailable" in result["error"]
        assert "action_token" in result["error"]
        slack.api_call.assert_not_called()
    else:
        assert result == {"info": "No public messages found for that query."}
        slack.api_call.assert_awaited_once_with(
            "assistant.search.context",
            json={
                "query": "shipping deadline",
                "channel_types": ["public_channel"],
                "content_types": ["messages"],
                "limit": 20,
            },
        )


def test_missing_file_access_returns_error(monkeypatch):
    run, slack = run_with(monkeypatch, {}, {})
    slack.files_info.side_effect = SlackApiError(
        "File is inaccessible", {"ok": False, "error": "file_not_found"}
    )
    assert "file_not_found" in call(run, "read_canvas", {"file_id": "F1"})["error"]
