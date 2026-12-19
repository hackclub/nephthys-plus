import logging
from datetime import datetime
from datetime import UTC

from slack_sdk.models.messages.chunk import MarkdownTextChunk
from slack_sdk.models.messages.chunk import TaskUpdateChunk
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.database.tables import AiResponse
from nephthys.database.tables import BotMessage
from nephthys.database.tables import Ticket
from nephthys.utils import ai_help
from nephthys.utils.ai import ai_available
from nephthys.utils.env import env

DISCLAIMER = (
    "_DISCLAIMER: this is a beta feature. this is an llm and may make mistakes. "
    "check important information. a helper will come by soon to confirm._"
)

_running: set[str] = set()
_last_seen: dict[str, str] = {}


async def ask_ai(
    channel: str, thread_ts: str, user_id: str, team_id: str, client: AsyncWebClient
) -> bool:
    """Post an AI answer in the thread. Returns True if an answer was posted."""
    ticket = (
        await Ticket.objects(Ticket.opened_by).where(Ticket.msg_ts == thread_ts).first()
    )
    if not ticket or ticket.opened_by.slack_id != user_id:
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            thread_ts=thread_ts,
            text="Only the person who asked the question can use this button.",
        )
        return False

    if not await ai_available():
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            thread_ts=thread_ts,
            text="The AI is unavailable right now. A helper will be along soon!",
        )
        return False

    if thread_ts in _running:
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            thread_ts=thread_ts,
            text="The AI is answering this question right now.",
        )
        return False
    if thread_ts in _last_seen:
        replies = await client.conversations_replies(channel=channel, ts=thread_ts)
        messages = replies.get("messages")
        if not messages:
            logging.error("No replies found for thread_ts=%s", thread_ts)
            return False
        if messages[-1]["ts"] <= _last_seen[thread_ts]:
            await client.chat_postEphemeral(
                channel=channel,
                user=user_id,
                thread_ts=thread_ts,
                text="Nothing new in the thread since the AI last answered. Reply first, then ask again.",
            )
            return False
    _running.add(thread_ts)

    stream = await client.chat_stream(
        channel=channel,
        thread_ts=thread_ts,
        recipient_team_id=team_id,
        recipient_user_id=user_id,
    )
    await stream.append(
        chunks=[TaskUpdateChunk(id="think", title="Thinking...", status="in_progress")]
    )
    try:
        text = await ai_help.answer(channel, thread_ts)
        # The initial task chunk starts the stream and supplies its message ts.
        # Save before publishing the answer so helpers never delete its only copy.
        if not stream.ts:
            raise ValueError("AI stream has no message timestamp")
        await AiResponse(
            channel_id=channel,
            message_ts=stream.ts,
            thread_ts=thread_ts,
            program=env.program,
            question=ticket.description,
            response=f"{DISCLAIMER}\n\n{text}",
            model=env.ai_help_model,
        ).save()
        await BotMessage(channel_id=channel, ts=stream.ts, ticket=ticket.id).save()
    except Exception:
        _running.discard(thread_ts)
        logging.exception(f"AI help failed for thread_ts={thread_ts}")
        await stream.stop(
            chunks=[TaskUpdateChunk(id="think", title="Failed", status="error")]
        )
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            thread_ts=thread_ts,
            text="Sorry, the AI couldn't answer that. A helper will be along soon!",
        )
        return False

    await stream.stop(
        chunks=[
            TaskUpdateChunk(id="think", title="Thought", status="complete"),
            MarkdownTextChunk(text=f"{DISCLAIMER}\n\n{text}"),
        ],
        blocks=[
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "BETA ask AI again"},
                        "action_id": "ask_ai",
                        "value": thread_ts,
                    }
                ],
            }
        ],
    )
    await Ticket.update({Ticket.ai_reply_at: datetime.now(UTC)}).where(
        (Ticket.msg_ts == thread_ts) & Ticket.ai_reply_at.is_null()
    )
    replies = await client.conversations_replies(channel=channel, ts=thread_ts)
    messages = replies.get("messages")
    if messages:
        _last_seen[thread_ts] = messages[-1]["ts"]
    else:
        logging.error("No replies found after answering thread_ts=%s", thread_ts)
    _running.discard(thread_ts)
    return True
