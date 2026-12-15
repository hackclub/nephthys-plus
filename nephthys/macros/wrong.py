from datetime import datetime
from datetime import UTC

from nephthys.database.tables import AiResponse
from nephthys.database.tables import BotMessage
from nephthys.macros.types import Macro
from nephthys.utils.env import env
from nephthys.utils.faq import is_event_suggestion
from nephthys.utils.ticket_methods import delete_message


class Wrong(Macro):
    name = "wrong"
    can_run_on_closed = True

    async def run(self, ticket, helper, **kwargs):
        answer = (
            await AiResponse.objects()
            .where(
                (AiResponse.channel_id == env.slack_help_channel)
                & (AiResponse.thread_ts == ticket.msg_ts)
                & (AiResponse.program == env.program)
                & AiResponse.removed_at.is_null()
            )
            .order_by(AiResponse.id, ascending=False)
            .first()
        )
        if not answer:
            answer = await self.recover_event_suggestion(ticket)
        if answer:
            # Commit feedback before deletion. A failed deletion can be retried
            # without losing the original report or the answer.
            if not answer.rejected_at:
                parts = kwargs.get("text", "").split(maxsplit=1)
                answer.rejected_by = helper.slack_id
                answer.reason = parts[1].strip() if len(parts) > 1 else None
                answer.rejected_at = datetime.now(UTC)
                await answer.save()
            await delete_message(answer.channel_id, answer.message_ts)
            answer.removed_at = datetime.now(UTC)
            await answer.save()
            text = "Removed the AI response and saved it with your feedback for future review."
        else:
            text = "No saved AI response or identifiable automatic event suggestion to remove in this thread. Unrelated replies were left alone."
        await env.slack_client.chat_postEphemeral(
            channel=env.slack_help_channel,
            thread_ts=ticket.msg_ts,
            user=helper.slack_id,
            text=text,
        )

    async def recover_event_suggestion(self, ticket):
        """Recover only tracked, bot-owned redirects matching our exact template."""
        channel = env.slack_help_channel
        bot_messages = await BotMessage.objects().where(
            (BotMessage.ticket == ticket.id) & (BotMessage.channel_id == channel)
        )
        if not bot_messages:
            return None
        saved = await AiResponse.objects().where(
            (AiResponse.channel_id == channel)
            & (AiResponse.thread_ts == ticket.msg_ts)
            & (AiResponse.program == env.program)
        )
        timestamps = {message.ts for message in bot_messages} - {
            answer.message_ts for answer in saved
        }
        if not timestamps:
            return None
        identity = await env.slack_client.auth_test()
        candidate = None
        cursor = None
        while True:
            page = await env.slack_client.conversations_replies(
                channel=channel,
                ts=ticket.msg_ts,
                cursor=cursor,
                limit=100,
                include_all_metadata=True,
            )
            for message in page.get("messages", []):
                if (
                    message.get("ts") in timestamps
                    and message.get("thread_ts") == ticket.msg_ts
                    and message.get("user") == identity["user_id"]
                    and message.get("bot_id") == identity["bot_id"]
                    and not message.get("metadata")
                    and is_event_suggestion(message.get("text", ""))
                ):
                    if candidate is None or message["ts"] > candidate["ts"]:
                        candidate = message
            cursor = (page.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        if candidate is None:
            return None
        answer = AiResponse(
            channel_id=channel,
            message_ts=candidate["ts"],
            thread_ts=ticket.msg_ts,
            program=env.program,
            question=ticket.description,
            response=candidate["text"],
            model="unknown (recovered event suggestion)",
        )
        await answer.save()
        return answer
