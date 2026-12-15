import re
from typing import Any
from typing import Dict

from slack_bolt.context.ack.async_ack import AsyncAck
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.database.tables import AiResponse
from nephthys.database.tables import User
from nephthys.events.app_home_opened import open_app_home
from nephthys.views.home import AppHomeView
from nephthys.views.home.ai_feedback import get_ai_feedback_modal

AI_FEEDBACK_NAV = re.compile(r"ai-feedback-(page|filter)-(reported|all)(?:-(\d+))?$")


async def _is_authorized(slack_id: str) -> bool:
    user = await User.objects().where(User.slack_id == slack_id).first()
    return bool(user and (user.helper or user.admin))


async def navigate_ai_feedback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()
    user_id = body["user"]["id"]
    match = AI_FEEDBACK_NAV.fullmatch(body["actions"][0]["action_id"])
    if not match:
        return
    filt = match.group(2)
    page = 1 if match.group(1) == "filter" else int(match.group(3) or 1)
    # The view itself gates content, so non-helpers get its helpers-only screen.
    await open_app_home(
        AppHomeView.AI_FEEDBACK, client, user_id, page=page, feedback_filter=filt
    )


async def open_ai_feedback_modal(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()
    user_id = body["user"]["id"]
    if not await _is_authorized(user_id):
        return
    record = (
        await AiResponse.objects()
        .where(AiResponse.id == int(body["actions"][0]["value"]))
        .first()
    )
    if not record:
        return
    await client.views_open(
        trigger_id=body["trigger_id"], view=get_ai_feedback_modal(record)
    )
