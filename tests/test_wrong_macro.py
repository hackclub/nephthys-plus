import asyncio
from types import SimpleNamespace
from typing import Any
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from piccolo.engine.sqlite import SQLiteEngine
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.actions import ask_ai as ai
from nephthys.database.enums import TicketStatus
from nephthys.database.tables import AiResponse
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.events.message_creation import handle_message_in_thread
from nephthys.macros import run_macro
from nephthys.utils.env import env


@pytest.fixture
def responses(monkeypatch, tmp_path):
    monkeypatch.setattr(
        AiResponse._meta, "_db", SQLiteEngine(path=str(tmp_path / "ai.db"))
    )
    monkeypatch.setattr(env, "slack_help_channel", "C_HELP")
    monkeypatch.setattr(env, "program", "help")
    monkeypatch.setattr(env, "helper_oauth", False)
    monkeypatch.setattr(env, "prometheus_api_key", None)
    monkeypatch.setattr(env, "workspace_admin_available", AsyncMock(return_value=True))
    client = SimpleNamespace(chat_delete=AsyncMock(), chat_postEphemeral=AsyncMock())
    monkeypatch.setattr(env, "slack_client", client)
    AiResponse.create_table().run_sync()
    return client


async def save_answer(**overrides):
    values: dict[str, Any] = dict(
        channel_id="C_HELP",
        message_ts="2.0",
        thread_ts="1.0",
        program="help",
        question="How do I submit my project?",
        response="An incorrect answer",
        model="test-model",
    )
    values.update(overrides)
    answer = AiResponse(**values)
    await answer.save()
    return answer


async def wrong(text="?wrong", status=TicketStatus.OPEN):
    return await run_macro(
        name="wrong",
        ticket=Ticket(id=1, msg_ts="1.0", status=status),
        helper=User(id=2, slack_id="U_HELPER", helper=True),
        macro_ts="9.0",
        text=text,
    )


def test_latest_answer_is_removed_and_feedback_survives(responses):
    async def scenario():
        await save_answer(message_ts="2.0")
        latest = await save_answer(message_ts="3.0", response="Wrong deadline")
        await save_answer(thread_ts="other-thread", message_ts="4.0")
        await save_answer(channel_id="C_OTHER", message_ts="5.0")
        await save_answer(program="other-program", message_ts="6.0")

        async def delete(**kwargs):
            if kwargs["ts"] == "9.0":
                return
            # The durable copy and report must exist before Slack is touched.
            saved = await AiResponse.objects().get(AiResponse.id == latest.id)
            assert saved is not None
            assert saved.response == "Wrong deadline"
            assert saved.question == "How do I submit my project?"
            assert saved.rejected_by == "U_HELPER"
            assert saved.reason == "The deadline is Friday"
            assert saved.rejected_at is not None
            assert saved.removed_at is None

        responses.chat_delete.side_effect = delete
        assert await wrong("?wrong The deadline is Friday", TicketStatus.CLOSED)
        saved = await AiResponse.objects().get(AiResponse.id == latest.id)
        assert saved is not None
        assert saved.removed_at is not None
        assert saved.model == "test-model"
        assert await AiResponse.count() == 5
        deletions = [
            call.kwargs["ts"] for call in responses.chat_delete.await_args_list
        ]
        assert deletions == ["3.0", "9.0"]

        responses.chat_delete.side_effect = None
        await wrong()
        assert responses.chat_delete.await_args_list[-2].kwargs["ts"] == "2.0"
        older = await AiResponse.objects().get(AiResponse.message_ts == "2.0")
        assert older is not None
        assert older.reason is None

    asyncio.run(scenario())


def test_no_answer_never_deletes_other_replies(responses):
    asyncio.run(wrong())
    # Only the helper's macro trigger goes through existing trigger cleanup.
    assert [call.kwargs["ts"] for call in responses.chat_delete.await_args_list] == [
        "9.0"
    ]
    assert (
        "No saved AI response" in responses.chat_postEphemeral.call_args.kwargs["text"]
    )


def test_failed_deletion_keeps_feedback_and_can_retry(responses):
    async def scenario():
        answer = await save_answer()
        responses.chat_delete.side_effect = SlackApiError(
            "denied", {"error": "cant_delete_message"}
        )
        with pytest.raises(SlackApiError):
            await wrong("?wrong Incorrect instructions")
        saved = await AiResponse.objects().get(AiResponse.id == answer.id)
        assert saved is not None
        assert saved.rejected_by == "U_HELPER"
        assert saved.reason == "Incorrect instructions"
        assert saved.removed_at is None
        responses.chat_delete.side_effect = None
        await wrong("?wrong A retry")
        saved = await AiResponse.objects().get(AiResponse.id == answer.id)
        assert saved is not None
        assert saved.reason == "Incorrect instructions"
        assert saved.removed_at is not None
        assert await AiResponse.count() == 1

    asyncio.run(scenario())


def test_failed_feedback_save_does_not_delete(responses, monkeypatch):
    async def scenario():
        await save_answer()
        monkeypatch.setattr(
            AiResponse, "save", AsyncMock(side_effect=RuntimeError("database down"))
        )
        with pytest.raises(RuntimeError, match="database down"):
            await wrong()
        responses.chat_delete.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("is_helper", [False, True])
def test_thread_workflow_only_allows_helpers(responses, monkeypatch, is_helper):
    ticket = SimpleNamespace(
        id=1,
        msg_ts="1.0",
        opened_by=SimpleNamespace(slack_id="U_OP"),
        status=TicketStatus.CLOSED,
        first_reply_at=None,
    )
    query = MagicMock()
    query.where.return_value.first = AsyncMock(return_value=ticket)
    monkeypatch.setattr(Ticket, "objects", MagicMock(return_value=query))
    update = MagicMock()
    update.where = AsyncMock()
    monkeypatch.setattr(Ticket, "update", MagicMock(return_value=update))

    async def scenario():
        answer = await save_answer()
        await handle_message_in_thread(
            {
                "channel": "C_HELP",
                "thread_ts": "1.0",
                "ts": "9.0",
                "user": "U_HELPER",
                "text": "?wrong Outdated",
            },
            User(id=2, slack_id="U_HELPER", helper=is_helper),
        )
        saved = await AiResponse.objects().get(AiResponse.id == answer.id)
        assert saved is not None
        assert (saved.removed_at is not None) is is_helper
        assert (saved.rejected_by == "U_HELPER") is is_helper
        assert ticket.status == TicketStatus.CLOSED
        if not is_helper:
            responses.chat_delete.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("save_fails", [False, True])
def test_ai_answer_is_saved_before_publishing(responses, monkeypatch, save_fails):
    ticket = SimpleNamespace(
        opened_by=SimpleNamespace(slack_id="U_OP"), description="Original question"
    )
    query = MagicMock()
    query.where.return_value.first = AsyncMock(return_value=ticket)
    monkeypatch.setattr(Ticket, "objects", MagicMock(return_value=query))
    update = MagicMock()
    update.where = AsyncMock()
    monkeypatch.setattr(Ticket, "update", MagicMock(return_value=update))
    monkeypatch.setattr(ai, "ai_available", AsyncMock(return_value=True))
    monkeypatch.setattr(ai.ai_help, "answer", AsyncMock(return_value="AI answer"))
    monkeypatch.setattr(ai, "_running", set())
    monkeypatch.setattr(ai, "_last_seen", {})
    stream = SimpleNamespace(ts="3.0", append=AsyncMock(), stop=AsyncMock())
    client = SimpleNamespace(
        chat_stream=AsyncMock(return_value=stream),
        chat_postEphemeral=AsyncMock(),
        conversations_replies=AsyncMock(return_value={"messages": [{"ts": "3.0"}]}),
    )

    async def stop(**kwargs):
        saved = await AiResponse.objects().first()
        if save_fails:
            assert saved is None
            assert len(kwargs["chunks"]) == 1  # Failed task, no answer published
        else:
            assert saved is not None
            assert saved.message_ts == "3.0"
            assert saved.question == "Original question"
            assert saved.response == f"{ai.DISCLAIMER}\n\nAI answer"

    stream.stop.side_effect = stop
    if save_fails:
        monkeypatch.setattr(
            AiResponse, "save", AsyncMock(side_effect=RuntimeError("database down"))
        )
    assert (
        asyncio.run(
            ai.ask_ai("C_HELP", "1.0", "U_OP", "T_TEAM", cast(AsyncWebClient, client))
        )
        is not save_fails
    )
    assert not ai._running
