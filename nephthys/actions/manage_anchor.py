import asyncio
import logging
import re
from typing import Any
from typing import Dict

from slack_bolt.context.ack.async_ack import AsyncAck
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.events.app_home_opened import open_app_home
from nephthys.utils.anchor import approve_change
from nephthys.utils.anchor import get_anchor
from nephthys.utils.anchor import is_helper
from nephthys.utils.anchor import link_channel_names
from nephthys.utils.anchor import notify_bts
from nephthys.utils.anchor import propose_change
from nephthys.utils.anchor import reject_change
from nephthys.utils.env import env
from nephthys.utils.rich_text import rich_text_to_mrkdwn
from nephthys.views.home import AppHomeView
from nephthys.views.modals.propose_anchor import get_propose_anchor_modal

# Slack broadcast / user-group mentions that would notify many people on every repost.
_BROADCAST_RE = re.compile(r"<!(channel|here|everyone)\b|<!subteam\^")


def _review_message(summary: str, proposal_id: int) -> tuple[list[dict], str]:
    """BTS notice with Approve (green) and Deny (red) buttons for a pending proposal."""
    value = str(proposal_id)
    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": summary}},
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Approve", "emoji": True},
                    "action_id": "anchor-approve",
                    "value": value,
                    "style": "primary",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Deny", "emoji": True},
                    "action_id": "anchor-reject",
                    "value": value,
                    "style": "danger",
                    "confirm": {
                        "title": {"type": "plain_text", "text": "Deny this change?"},
                        "text": {
                            "type": "plain_text",
                            "text": "This discards the pending anchor change.",
                        },
                        "confirm": {"type": "plain_text", "text": "Deny"},
                        "deny": {"type": "plain_text", "text": "Cancel"},
                    },
                },
            ],
        },
    ]
    return blocks, summary


async def open_propose_anchor_modal(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()
    user_id = body["user"]["id"]
    # One round-trip for both reads so we open the modal well within Slack's
    # ~3s trigger_id window.
    helper, anchor = await asyncio.gather(
        is_helper(user_id), get_anchor(env.slack_help_channel)
    )
    if not helper:
        return
    await client.views_open(
        trigger_id=body["trigger_id"],
        view=get_propose_anchor_modal(anchor.text if anchor else None),
    )


async def propose_anchor_view_callback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    user_id = body["user"]["id"]
    if not await is_helper(user_id):
        await ack()
        return
    text = rich_text_to_mrkdwn(
        body["view"]["state"]["values"]["anchor_text"]["anchor_text"]["rich_text_value"]
    )
    if not text:
        await ack(
            response_action="errors",
            errors={"anchor_text": "Please write the anchor message."},
        )
        return
    if _BROADCAST_RE.search(text):
        # The anchor is reposted every time it's buried, so a broadcast mention would
        # re-notify the whole channel repeatedly. Block it at proposal time.
        await ack(
            response_action="errors",
            errors={
                "anchor_text": "The anchor can't mention @channel, @here, @everyone or a user group."
            },
        )
        return
    await ack()
    text = await link_channel_names(text)
    current = await get_anchor(env.slack_help_channel)
    proposal = await propose_change(
        env.slack_help_channel, text, user_id, current.enabled if current else True
    )
    summary = f":pushpin: <@{user_id}> proposed a new help channel anchor message.\n>>> {text[:2500]}"
    blocks, fallback = _review_message(summary, proposal.id)
    await notify_bts(fallback, blocks=blocks)
    logging.info(f"Anchor change proposed by <@{user_id}> in {env.slack_help_channel}")
    await open_app_home(AppHomeView.DECISIONS, client, user_id)


async def approve_anchor_callback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()
    user_id = body["user"]["id"]
    if not await is_helper(user_id):
        return
    result = await approve_change(
        env.slack_help_channel, user_id, int(body["actions"][0]["value"])
    )
    logging.info(
        f"Anchor approval by <@{user_id}> in {env.slack_help_channel}: {result}"
    )
    if result["status"] in ("recorded", "applied"):
        outcome = (
            "the change is now live"
            if result["status"] == "applied"
            else f"{result['count']}/{result['required']} approvals"
        )
        await notify_bts(
            f":white_check_mark: <@{user_id}> approved the pending anchor change: {outcome}."
        )
    await open_app_home(AppHomeView.DECISIONS, client, user_id)


async def reject_anchor_callback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()
    user_id = body["user"]["id"]
    if not await is_helper(user_id):
        return
    if await reject_change(env.slack_help_channel, int(body["actions"][0]["value"])):
        await notify_bts(f":x: <@{user_id}> rejected the pending anchor change.")
    logging.info(f"Anchor change rejected by <@{user_id}> in {env.slack_help_channel}")
    await open_app_home(AppHomeView.DECISIONS, client, user_id)


async def toggle_anchor_callback(
    ack: AsyncAck, body: Dict[str, Any], client: AsyncWebClient
) -> None:
    await ack()
    user_id = body["user"]["id"]
    if not await is_helper(user_id):
        return
    anchor = await get_anchor(env.slack_help_channel)
    if not anchor:
        return
    enabled = body["actions"][0]["value"] == "on"
    proposal = await propose_change(
        env.slack_help_channel, anchor.text, user_id, enabled
    )
    summary = f":pushpin: <@{user_id}> proposed turning the help channel anchor {'on' if enabled else 'off'}."
    blocks, fallback = _review_message(summary, proposal.id)
    await notify_bts(fallback, blocks=blocks)
    await open_app_home(AppHomeView.DECISIONS, client, user_id)
