import logging
from typing import Any

from slack_sdk.errors import SlackApiError
from starlette.requests import Request
from starlette.responses import JSONResponse

from nephthys.api.auth import api_key_owner
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.macros.forward import FORWARD_EVENT_TYPE
from nephthys.utils.env import env
from nephthys.utils.slack_user import get_user_profile

WEB_REPLY_EVENT_TYPE = "nephthys_plus_web_reply"


def slack_escape(text: str) -> str:
    # Stops website visitors from sending <!channel> pings or fake mentions
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def read_body(req: Request) -> tuple[str, str | None] | None:
    """The (text, name) a website sent, or None if there's no usable text."""
    try:
        body = await req.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    text, name = body.get("text"), body.get("name")
    if not isinstance(text, str) or not text.strip():
        return None
    return text, name.strip() if isinstance(name, str) and name.strip() else None


async def post_as_website(
    owner: User, text: str, name: str | None, metadata: dict, thread_ts: str | None
) -> str:
    profile = await get_user_profile(owner.slack_id)
    # The key owner's name stays visible, so helpers know who's accountable for the website
    username = (
        f"{name} via {profile.display_name()}" if name else profile.display_name()
    )
    res = await env.slack_client.chat_postMessage(
        channel=env.slack_help_channel,
        thread_ts=thread_ts,
        text=slack_escape(text),
        username=username,
        icon_url=profile.profile_pic_512x(),
        metadata=metadata,
    )
    ts = res["ts"]
    if not isinstance(ts, str):
        raise ValueError("Slack did not return a message timestamp")
    return ts


async def create_ticket(req: Request):
    """Posts a question to the help channel for the API key's owner.

    The ticket itself is made by the usual message handler (the forward
    metadata makes it accept a bot message), so it may take a few seconds to
    show up in /api/ticket?ts=.
    """
    owner = await api_key_owner(req)
    if owner is None:
        return JSONResponse({"error": "api_key_required"}, status_code=401)
    body = await read_body(req)
    if body is None:
        return JSONResponse({"error": "missing_text"}, status_code=400)
    text, name = body
    metadata = {
        "event_type": FORWARD_EVENT_TYPE,
        "event_payload": {"source_user_id": owner.slack_id, "ticket": True},
    }
    try:
        ts = await post_as_website(owner, text, name, metadata, thread_ts=None)
    except SlackApiError as e:
        logging.warning(f"Couldn't post web ticket owner_id={owner.id}: {e}")
        return JSONResponse({"error": "slack_error"}, status_code=502)
    return JSONResponse({"ts": ts}, status_code=201)


def message_to_json(message: dict[str, Any], owner: User) -> dict:
    payload = (message.get("metadata") or {}).get("event_payload") or {}
    sender = payload.get("source_user_id") or message.get("user")
    return {
        "ts": message["ts"],
        "text": message.get("text", ""),
        "user": sender,
        "name": message.get("username"),
        "from_author": sender == owner.slack_id,
        "bot": bool(message.get("bot_id")) and not payload,
    }


async def ticket_messages(req: Request):
    """GET: the ticket's Slack thread. POST: reply in it as the ticket author.

    Only works on tickets the API key's owner opened.
    """
    owner = await api_key_owner(req)
    if owner is None:
        return JSONResponse({"error": "api_key_required"}, status_code=401)
    ts = req.query_params.get("ts", "")
    ticket = (
        await Ticket.objects()
        .where((Ticket.msg_ts == ts) & (Ticket.opened_by == owner.id))
        .first()
    )
    if not ticket:
        return JSONResponse({"error": "ticket_not_found"}, status_code=404)

    try:
        if req.method == "POST":
            body = await read_body(req)
            if body is None:
                return JSONResponse({"error": "missing_text"}, status_code=400)
            text, name = body
            metadata = {
                "event_type": WEB_REPLY_EVENT_TYPE,
                "event_payload": {"source_user_id": owner.slack_id},
            }
            reply_ts = await post_as_website(
                owner, text, name, metadata, thread_ts=ticket.msg_ts
            )
            return JSONResponse({"ts": reply_ts}, status_code=201)

        # shortcut: first 200 messages only, add cursor paging if threads ever get that long
        res = await env.slack_client.conversations_replies(
            channel=env.slack_help_channel,
            ts=ticket.msg_ts,
            limit=200,
            include_all_metadata=True,
        )
    except SlackApiError as e:
        logging.warning(f"Web ticket thread call failed ticket_id={ticket.id}: {e}")
        return JSONResponse({"error": "slack_error"}, status_code=502)
    return JSONResponse([message_to_json(m, owner) for m in res.get("messages") or []])
