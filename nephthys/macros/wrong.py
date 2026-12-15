from datetime import datetime
from datetime import UTC

from nephthys.database.tables import AiResponse
from nephthys.macros.types import Macro
from nephthys.utils.env import env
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
            text = "No saved AI response to remove in this thread. Only answers generated after this feature was installed can be removed with ?wrong."
        else:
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
        await env.slack_client.chat_postEphemeral(
            channel=env.slack_help_channel,
            thread_ts=ticket.msg_ts,
            user=helper.slack_id,
            text=text,
        )
