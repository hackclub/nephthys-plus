from typing import Any
from typing import Dict

from slack_bolt.context.ack.async_ack import AsyncAck
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.actions.resolve import resolve
from nephthys.database.tables import User
from nephthys.views.modals.resolve_confirm import get_resolve_confirm_modal


async def resolve_confirm_view_callback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()  # ack first, because resolve() makes slow AI calls
    ts = body["view"]["private_metadata"]
    slack_id = body["user"]["id"]
    selected = body["view"]["state"]["values"]["dont_show"]["dont_show"][
        "selected_options"
    ]
    if selected:
        await User.update({User.skip_resolve_confirm: True}).where(
            User.slack_id == slack_id
        )
    await resolve(ts, slack_id, client)


async def resolve_button_callback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()
    ts = body["actions"][0]["value"]  # the ticket's msg_ts
    slack_id = body["user"]["id"]
    user = await User.objects().where(User.slack_id == slack_id).first()
    if user and user.skip_resolve_confirm:
        await resolve(ts, slack_id, client)  # opted out: resolve right away
        return
    try:
        thread = await client.conversations_replies(
            channel=body["channel"]["id"], ts=ts, limit=3
        )
        answered = len(thread["messages"] or []) > 2
    except SlackApiError:
        answered = False
    if answered:
        await resolve(ts, slack_id, client)
        return
    await client.views_open(
        trigger_id=body["trigger_id"], view=get_resolve_confirm_modal(ts)
    )
