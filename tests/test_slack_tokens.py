import asyncio
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from slack_sdk.errors import SlackApiError

from nephthys.utils import attachments
from nephthys.utils import delete_thread
from nephthys.utils import faq
from nephthys.utils.env import env
from nephthys.utils.env import Environment


@pytest.mark.parametrize("user_token", [None, "", "xoxp-test"])
def test_user_token_is_optional(monkeypatch, user_token):
    if user_token is None:
        monkeypatch.delenv("SLACK_USER_TOKEN", raising=False)
    else:
        monkeypatch.setenv("SLACK_USER_TOKEN", user_token)
    configured = Environment()
    assert configured.slack_user_token == (user_token or None)
    slack = SimpleNamespace(
        auth_test=AsyncMock(return_value={"user_id": "U_ADMIN"}),
        users_info=AsyncMock(return_value={"user": {"is_admin": True}}),
    )
    monkeypatch.setattr(configured, "slack_client", slack)
    assert asyncio.run(configured.workspace_admin_available()) is bool(user_token)
    if not user_token:
        slack.auth_test.assert_not_called()
        slack.users_info.assert_not_called()
    else:
        slack.auth_test.assert_awaited_once_with(token=user_token)


@pytest.fixture(params=[None, "xoxp-test"])
def selected_token(monkeypatch, request):
    monkeypatch.setattr(env, "slack_user_token", request.param)
    monkeypatch.setattr(env, "slack_bot_token", "xoxb-test")
    return request.param or "xoxb-test"


@pytest.fixture
def download(monkeypatch):
    response = MagicMock(status=200, content_type="text/plain")
    response.__aenter__.return_value = response
    session = SimpleNamespace(get=MagicMock(return_value=response))
    monkeypatch.setattr(env, "session", session, raising=False)
    return session, response


def test_faq_fetch_uses_selected_token(monkeypatch, selected_token, download):
    session, response = download
    response.text = AsyncMock(
        return_value='<h2 id="shipping">How do I ship?</h2><p>Press Ship.</p>'
    )
    slack = SimpleNamespace(
        files_info=AsyncMock(
            return_value={"file": {"url_private_download": "https://files.test/faq"}}
        )
    )
    client = MagicMock(return_value=slack)
    monkeypatch.setattr(faq, "AsyncWebClient", client)
    monkeypatch.setattr(env.transcript, "faq_canvas_id", "F_FAQ")
    monkeypatch.setattr(env.transcript, "faq_events_question", "")
    monkeypatch.setattr(faq, "faq_entries", [])
    monkeypatch.setattr(faq, "_last_refresh_failed", False)
    monkeypatch.setattr(faq, "sync_canvas_to_kb", AsyncMock())

    asyncio.run(faq.refresh_faq_entries())

    assert [(e.question, e.answer) for e in faq.faq_entries] == [
        ("How do I ship?", "Press Ship.")
    ]
    client.assert_called_once_with(token=selected_token)
    slack.files_info.assert_awaited_once_with(file="F_FAQ")
    assert session.get.call_args.kwargs["headers"] == {
        "Authorization": f"Bearer {selected_token}"
    }


def test_attachments_use_selected_token(selected_token, download):
    session, response = download

    async def chunks(_):
        yield b"Order 123: "
        yield b"shipped"

    response.content.iter_chunked = chunks
    parts = asyncio.run(
        attachments.attachment_parts(
            [
                {
                    "id": "F_TEXT",
                    "name": "order.txt",
                    "mimetype": "text/plain",
                    "url_private": "https://files.test/order",
                }
            ]
        )
    )
    assert parts == [
        {
            "type": "text",
            "text": "[Attachment 1: order.txt (text/plain)]\nOrder 123: shipped",
        }
    ]
    assert session.get.call_args.kwargs["headers"] == {
        "Authorization": f"Bearer {selected_token}"
    }


@pytest.mark.parametrize("error", [None, "cant_delete_message", "no_permission"])
def test_delete_queue_respects_token_permissions(
    monkeypatch, selected_token, error, caplog
):
    slack = SimpleNamespace(chat_delete=AsyncMock())
    if error:
        slack.chat_delete.side_effect = SlackApiError(
            "Deletion denied", {"ok": False, "error": error}
        )
    monkeypatch.setattr(delete_thread, "client", slack)

    async def process():
        queue = asyncio.Queue()
        monkeypatch.setattr(delete_thread, "delete_queue", queue)
        await delete_thread.add_message_to_delete_queue("C_HELP", "123.456")
        worker = asyncio.create_task(delete_thread.process_queue())
        try:
            await asyncio.wait_for(queue.join(), timeout=2)
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        assert queue.empty()

    asyncio.run(process())
    slack.chat_delete.assert_awaited_once_with(
        channel="C_HELP", ts="123.456", as_user=True, token=selected_token
    )
    if error:
        assert "Successfully deleted" not in caplog.text
        if selected_token == "xoxb-test":
            assert "bot token can only delete its own messages" in caplog.text
            assert "Additional bot scopes do not allow" in caplog.text
        else:
            assert error in caplog.text


def test_thread_fetch_uses_selected_token(monkeypatch, selected_token):
    slack = SimpleNamespace(
        conversations_replies=AsyncMock(return_value={"messages": [{"ts": "2"}]})
    )
    monkeypatch.setattr(delete_thread, "client", slack)

    async def enqueue():
        queue = asyncio.Queue()
        monkeypatch.setattr(delete_thread, "delete_queue", queue)
        await delete_thread.add_thread_to_delete_queue("C_HELP", "1")
        assert [queue.get_nowait(), queue.get_nowait()] == [
            ("C_HELP", "1"),
            ("C_HELP", "2"),
        ]

    asyncio.run(enqueue())
    slack.conversations_replies.assert_awaited_once_with(
        channel="C_HELP", ts="1", token=selected_token
    )
