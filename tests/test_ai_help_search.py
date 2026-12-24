import asyncio
from unittest.mock import AsyncMock

from slack_sdk.errors import SlackApiError

from nephthys.utils import ai_help


def tool_names(can_search: bool):
    return [t["function"]["name"] for t in ai_help.available_tools(can_search)]


def test_search_tool_follows_availability():
    assert "search_messages" not in tool_names(False)
    assert "search_messages" in tool_names(True)


def test_action_token_searches_as_the_bot(monkeypatch):
    api_call = AsyncMock(return_value={"results": {"messages": []}})
    monkeypatch.setattr(ai_help.env.slack_client, "api_call", api_call)

    asyncio.run(ai_help._Run("act-123").search_messages("login"))

    assert api_call.call_args.kwargs["json"]["action_token"] == "act-123"


def test_search_results_are_mapped(monkeypatch):
    permalink = "https://x.slack.com/archives/C1/p2?thread_ts=1700000000.000100"
    api_call = AsyncMock(
        return_value={
            "results": {
                "messages": [
                    {
                        "author_user_id": "U12345678",
                        "author_name": "orpheus",
                        "channel_id": "C1",
                        "channel_name": "help",
                        "message_ts": "1700000000.000200",
                        "content": "try again",
                        "permalink": permalink,
                    }
                ]
            }
        }
    )
    monkeypatch.setattr(ai_help.AsyncWebClient, "api_call", api_call)
    run = ai_help._Run()

    [result] = asyncio.run(run.search_messages("login error"))

    assert result["author"] == "{{U12345678|orpheus}}"
    assert result["thread_ts"] == "1700000000.000100"
    assert result["text"] == "try again"
    assert run.channels == {"help": "C1"}
    assert api_call.call_args.kwargs["json"]["channel_types"] == ["public_channel"]
    assert "action_token" not in api_call.call_args.kwargs["json"]


def test_unusable_search_falls_back_to_past_tickets(monkeypatch):
    error = SlackApiError("nope", {"ok": False, "error": "missing_scope"})
    monkeypatch.setattr(
        ai_help.env.slack_client, "api_call", AsyncMock(side_effect=error)
    )
    run = ai_help._Run("act-123")

    asyncio.run(run.call_tool("search_messages", {"query": "login"}))

    assert not run.can_search
    assert "search_past_tickets" in tool_names(run.can_search)


def test_searches_are_capped(monkeypatch):
    run = ai_help._Run("act-123")
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(run, "search_messages", search)

    for _ in range(ai_help.MAX_SEARCHES + 2):
        asyncio.run(run.call_tool("search_messages", {"query": "login"}))

    assert search.await_count == ai_help.MAX_SEARCHES
