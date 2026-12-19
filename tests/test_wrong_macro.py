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
from nephthys.database.tables import BotMessage
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.events.message_creation import handle_message_in_thread
from nephthys.macros import run_macro
from nephthys.utils.env import env
from nephthys.utils.ticket_methods import reply_to_ticket


@pytest.fixture
def responses(monkeypatch, tmp_path):
    engine = SQLiteEngine(path=str(tmp_path / "ai.db"))
    monkeypatch.setattr(AiResponse._meta, "_db", engine)
    monkeypatch.setattr(BotMessage._meta, "_db", engine)
    monkeypatch.setattr(env, "slack_help_channel", "C_HELP")
    monkeypatch.setattr(env, "program", "help")
    monkeypatch.setattr(env, "helper_oauth", False)
    monkeypatch.setattr(env, "prometheus_api_key", None)
    monkeypatch.setattr(env, "workspace_admin_available", AsyncMock(return_value=True))
    client = SimpleNamespace(
        chat_delete=AsyncMock(),
        chat_postEphemeral=AsyncMock(),
        auth_test=AsyncMock(return_value={"user_id": "U_BOT", "bot_id": "B_BOT"}),
        conversations_replies=AsyncMock(return_value={"messages": []}),
        chat_postMessage=AsyncMock(
            return_value={"message": {"ts": "3.0", "thread_ts": "1.0"}}
        ),
    )
    monkeypatch.setattr(env, "slack_client", client)
    AiResponse.create_table().run_sync()
    # BotMessage only needs the referenced ticket ID in these persistence tests.
    AiResponse.raw('CREATE TABLE "Ticket" (id INTEGER PRIMARY KEY)').run_sync()
    AiResponse.raw('INSERT INTO "Ticket" (id) VALUES (1), (2)').run_sync()
    BotMessage.create_table().run_sync()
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
        ticket=Ticket(
            id=1, msg_ts="1.0", description="Where do leaders ask?", status=status
        ),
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


def test_untracked_event_suggestion_is_preserved_before_removal(responses):
    async def scenario():
        await BotMessage(ts="2.0", channel_id="C_HELP", ticket=1).save()
        await BotMessage(ts="3.0", channel_id="C_HELP", ticket=1).save()
        responses.conversations_replies.side_effect = [
            {
                "messages": [event_reply(ts="2.0")],
                "response_metadata": {"next_cursor": "next"},
            },
            {
                "messages": [
                    event_reply(ts="3.0"),
                    {
                        "ts": "4.0",
                        "text": "please continue this in <#CLEADERS>!",
                        "user": "U_HELPER",
                        "thread_ts": "1.0",
                    },
                ]
            },
        ]

        async def delete(**kwargs):
            if kwargs["ts"] == "9.0":
                return
            assert kwargs["ts"] == "3.0"
            saved = await AiResponse.objects().first()
            assert saved is not None
            assert (
                saved.response == "hey, is this Boba Drops? if so then ask in <#CBOBA>"
            )
            assert saved.question == "Where do leaders ask?"
            assert saved.reason == "this is leaders not boba"
            assert saved.rejected_by == "U_HELPER"
            assert saved.removed_at is None
            assert saved.model == "unknown (recovered event suggestion)"

        responses.chat_delete.side_effect = delete
        await wrong("?wrong this is leaders not boba")
        saved = await AiResponse.objects().first()
        assert saved is not None and saved.removed_at is not None
        assert await AiResponse.count() == 1

    asyncio.run(scenario())


def event_reply(**overrides):
    return {
        "ts": "2.0",
        "thread_ts": "1.0",
        "user": "U_BOT",
        "bot_id": "B_BOT",
        "text": "hey, is this Boba Drops? if so then ask in <#CBOBA>",
        "blocks": [{"type": "rich_text", "elements": []}],
        **overrides,
    }


@pytest.mark.parametrize("failure", ["save", "delete"])
def test_recovery_failures_are_safe_to_retry(responses, monkeypatch, failure):
    async def scenario():
        await BotMessage(ts="2.0", channel_id="C_HELP", ticket=1).save()
        responses.conversations_replies.return_value = {"messages": [event_reply()]}
        with monkeypatch.context() as patch:
            if failure == "save":
                patch.setattr(
                    AiResponse,
                    "save",
                    AsyncMock(side_effect=RuntimeError("database down")),
                )
                with pytest.raises(RuntimeError):
                    await wrong("?wrong Incorrect redirect")
                responses.chat_delete.assert_not_awaited()
            else:
                responses.chat_delete.side_effect = SlackApiError(
                    "denied", {"error": "cant_delete_message"}
                )
                with pytest.raises(SlackApiError):
                    await wrong("?wrong Incorrect redirect")
                saved = await AiResponse.objects().first()
                assert saved is not None and saved.reason == "Incorrect redirect"
                assert saved.removed_at is None
                responses.chat_delete.side_effect = None
        await wrong("?wrong Incorrect redirect")
        saved = await AiResponse.objects().first()
        assert saved is not None and saved.removed_at is not None
        assert await AiResponse.count() == 1
        responses.chat_delete.reset_mock()
        await wrong()
        assert [
            call.kwargs["ts"] for call in responses.chat_delete.await_args_list
        ] == ["9.0"]
        assert await AiResponse.count() == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "overrides,tracked",
    [
        ({"user": "U_HELPER", "bot_id": None}, True),
        ({"user": "U_OTHER_BOT", "bot_id": "B_OTHER"}, True),
        ({"thread_ts": "other-thread"}, True),
        ({"text": "Welcome to the help channel!"}, True),
        (
            {
                "text": "hey, is this Boba Drops? if so then ask in <#CBOBA> and delete this too"
            },
            True,
        ),
        ({"metadata": {"event_type": "nephthys_macro_reply"}}, True),
        ({}, False),
    ],
)
def test_recovery_leaves_unrelated_messages_alone(responses, overrides, tracked):
    async def scenario():
        if tracked:
            await BotMessage(ts="2.0", channel_id="C_HELP", ticket=1).save()
        else:
            await BotMessage(ts="2.0", channel_id="C_OTHER", ticket=1).save()
            await BotMessage(ts="2.0", channel_id="C_HELP", ticket=2).save()
        responses.conversations_replies.return_value = {
            "messages": [event_reply(**overrides)]
        }
        await wrong()
        assert await AiResponse.count() == 0
        assert [
            call.kwargs["ts"] for call in responses.chat_delete.await_args_list
        ] == ["9.0"]

    asyncio.run(scenario())


@pytest.mark.parametrize("ai_model", [None, "jev-faq-model", "local-faq"])
def test_automatic_suggestions_are_saved_but_regular_replies_are_not(
    responses, ai_model
):
    async def scenario():
        await reply_to_ticket(
            Ticket(id=1, msg_ts="1.0", description="Where do leaders ask?"),
            cast(AsyncWebClient, responses),
            "hey, is this Boba Drops? if so then ask in <#CBOBA>",
            ai_model=ai_model,
        )
        saved = await AiResponse.objects().first()
        if ai_model is None:
            assert saved is None
        else:
            assert saved is not None
            assert saved.model == ai_model
            assert saved.message_ts == "3.0"
            assert saved.question == "Where do leaders ask?"
            await wrong("?wrong this is leaders not boba")
            saved = await AiResponse.objects().first()
            assert saved is not None and saved.removed_at is not None
            assert saved.reason == "this is leaders not boba"
            responses.conversations_replies.assert_not_awaited()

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
        id=1,
        opened_by=SimpleNamespace(slack_id="U_OP"),
        description="Original question",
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
    assert bool(BotMessage.objects().run_sync()) is not save_fails
    assert not ai._running
