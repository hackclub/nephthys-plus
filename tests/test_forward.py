import asyncio
from types import SimpleNamespace
from typing import Any
from typing import cast
from unittest.mock import AsyncMock

from nephthys.macros import forward
from nephthys.utils.env import env

SCREENSHOT = {
    "id": "F_SCREENSHOT",
    "name": "error.png",
    "mimetype": "image/png",
    "filetype": "png",
    "mode": "hosted",
}
REPLY_PHOTO = {
    "id": "F_REPLY",
    "name": "IMG_0001.jpg",
    "mimetype": "image/jpeg",
    "filetype": "jpg",
    "mode": "hosted",
}
LOG_FILE = {
    "id": "F_LOG",
    "name": "build.log",
    "mimetype": "text/plain",
    "filetype": "text",
    "mode": "hosted",
}


def run_forward(monkeypatch, messages):
    client = SimpleNamespace(
        auth_test=AsyncMock(return_value={"user_id": "U_BOT", "bot_id": "B_BOT"}),
        conversations_replies=AsyncMock(return_value={"messages": messages}),
        chat_postMessage=AsyncMock(return_value={"message": {"ts": "200.000001"}}),
        chat_postEphemeral=AsyncMock(),
    )
    profile = SimpleNamespace(
        display_name=lambda: "Someone", profile_pic_512x=lambda: None
    )
    monkeypatch.setattr(env, "slack_client", client)
    monkeypatch.setattr(env, "slack_help_channel", "C_HELP")
    monkeypatch.setattr(forward, "get_user_profile", AsyncMock(return_value=profile))
    monkeypatch.setattr(forward, "reply_to_ticket", AsyncMock())
    monkeypatch.setattr(forward, "resolve", AsyncMock())
    monkeypatch.setattr(forward, "reopen_blocks", lambda text, ticket: [])
    monkeypatch.setattr(forward.asyncio, "sleep", AsyncMock())

    ticket = SimpleNamespace(
        msg_ts="100.000001", opened_by=SimpleNamespace(slack_id="U_ASKER")
    )
    helper = SimpleNamespace(slack_id="U_HEIDI")
    asyncio.run(
        forward.Forward().run(
            cast(Any, ticket), cast(Any, helper), text="?forward <#C0DEST>"
        )
    )
    client.chat_postEphemeral.assert_not_called()
    return [call.kwargs for call in client.chat_postMessage.call_args_list]


def image_file_ids(blocks):
    return [
        block["slack_file"]["id"]
        for block in blocks or []
        if block.get("type") == "image"
    ]


def test_forward_keeps_images_from_question_and_replies(monkeypatch):
    question_blocks = [{"type": "rich_text", "elements": []}]
    posts = run_forward(
        monkeypatch,
        [
            {
                "ts": "100.000001",
                "user": "U_ASKER",
                "text": "my build fails, see screenshot",
                "blocks": question_blocks,
                "files": [SCREENSHOT, LOG_FILE],
            },
            {
                "ts": "100.000002",
                "user": "U_ASKER",
                "text": "",
                "files": [REPLY_PHOTO],
            },
        ],
    )

    question, reply = posts
    assert question["channel"] == "C0DEST"
    assert question["blocks"][0] == question_blocks[0]
    assert image_file_ids(question["blocks"]) == ["F_SCREENSHOT"]
    assert reply["thread_ts"] == "200.000001"
    assert image_file_ids(reply["blocks"]) == ["F_REPLY"]


def test_forward_question_that_is_only_an_image(monkeypatch):
    posts = run_forward(
        monkeypatch,
        [{"ts": "100.000001", "user": "U_ASKER", "text": "", "files": [SCREENSHOT]}],
    )

    assert image_file_ids(posts[0]["blocks"]) == ["F_SCREENSHOT"]
    assert posts[0]["text"].strip()
