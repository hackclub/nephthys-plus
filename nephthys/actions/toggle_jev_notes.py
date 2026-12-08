from typing import Any
from typing import Dict

from slack_bolt.async_app import AsyncAck
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.database.tables import User
from nephthys.events.app_home_opened import open_app_home
from nephthys.views.home import AppHomeView


async def toggle_jev_notes_callback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
):
    await ack()
    slack_id = body["user"]["id"]
    user = await User.objects().where(User.slack_id == slack_id).first()
    if not user:
        return
    user.hide_jev_notes = not user.hide_jev_notes
    await user.save()
    await open_app_home(AppHomeView.PREFERENCES, client, slack_id)
