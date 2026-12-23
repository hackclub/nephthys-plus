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
HCA_HEADER = "x-hack-club-auth"


class BadVisitorToken(Exception):
    """The website sent a Hack Club Auth token that HCA won't vouch for."""


def slack_escape(text: str) -> str:
    # Stops website visitors from sending <!channel> pings or fake mentions
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def visitor_slack_id(req: Request) -> str | None:
    """The Slack ID behind the visitor's Hack Club Auth token, if the website sent one.

    Asking HCA ourselves means a website can't claim to be anyone it likes.
    """
    token = req.headers.get(HCA_HEADER)
    if not token:
        return None
    base_url = env.hca.base_url if env.hca else "https://auth.hackclub.com"
    # shortcut: one HCA call per request, cache by token if the widget's polling ever hurts
    async with env.session.get(
        f"{base_url}/api/v1/me", headers={"Authorization": f"Bearer {token}"}
    ) as res:
        if res.status != 200:
            raise BadVisitorToken()
        identity = (await res.json()).get("identity") or {}
    slack_id = identity.get("slack_id")
    if not isinstance(slack_id, str) or not slack_id:
        raise BadVisitorToken()
    return slack_id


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


async def post_to_help(
    *,
    owner: User,
    visitor: str | None,
    text: str,
    name: str | None,
    metadata: dict,
    thread_ts: str | None = None,
) -> str:
    """Posts with the bot, wearing the visitor's Slack name and picture when we know who they are."""
    owner_profile = await get_user_profile(owner.slack_id)
    text = slack_escape(text)
    if visitor:
        profile = await get_user_profile(visitor)
        username = profile.display_name()
        if not thread_ts:
            # The mention makes Slack notify them and follow the thread for them
            text += f"\n\n_<@{visitor}> asked this on {owner_profile.display_name()}'s website_"
    else:
        profile = owner_profile
        # The key owner's name stays visible, so helpers know who's accountable for the website
        username = (
            f"{name} via {profile.display_name()}" if name else profile.display_name()
        )
    res = await env.slack_client.chat_postMessage(
        channel=env.slack_help_channel,
        thread_ts=thread_ts,
        text=text,
        username=username,
        icon_url=profile.profile_pic_512x(),
        metadata=metadata,
    )
    ts = res["ts"]
    if not isinstance(ts, str):
        raise ValueError("Slack did not return a message timestamp")
    return ts


async def who_is_asking(req: Request) -> tuple[User, str | None] | JSONResponse:
    owner = await api_key_owner(req)
    if owner is None:
        return JSONResponse({"error": "api_key_required"}, status_code=401)
    try:
        return owner, await visitor_slack_id(req)
    except BadVisitorToken:
        return JSONResponse({"error": "invalid_hca_token"}, status_code=401)


async def create_ticket(req: Request):
    """Posts a question to the help channel, as the visitor if the website sent
    their Hack Club Auth token, otherwise as the API key's owner.

    The ticket itself is made by the usual message handler (the forward
    metadata makes it accept a bot message), so it may take a few seconds to
    show up in /api/ticket?ts=.
    """
    asker = await who_is_asking(req)
    if isinstance(asker, JSONResponse):
        return asker
    owner, visitor = asker
    body = await read_body(req)
    if body is None:
        return JSONResponse({"error": "missing_text"}, status_code=400)
    text, name = body
    metadata = {
        "event_type": FORWARD_EVENT_TYPE,
        "event_payload": {"source_user_id": visitor or owner.slack_id, "ticket": True},
    }
    try:
        ts = await post_to_help(
            owner=owner, visitor=visitor, text=text, name=name, metadata=metadata
        )
    except SlackApiError as e:
        logging.warning(f"Couldn't post web ticket owner_id={owner.id}: {e}")
        return JSONResponse({"error": "slack_error"}, status_code=502)
    return JSONResponse({"ts": ts}, status_code=201)


def message_to_json(message: dict[str, Any], author: str) -> dict:
    payload = (message.get("metadata") or {}).get("event_payload") or {}
    sender = payload.get("source_user_id") or message.get("user")
    return {
        "ts": message["ts"],
        "text": message.get("text", ""),
        "user": sender,
        "name": message.get("username"),
        "from_author": sender == author,
        "bot": bool(message.get("bot_id")) and not payload,
    }


async def ticket_messages(req: Request):
    """GET: the ticket's Slack thread. POST: reply in it as the ticket author.

    Only works on tickets opened by the visitor (with their HCA token) or, without
    one, by the API key's owner.
    """
    asker = await who_is_asking(req)
    if isinstance(asker, JSONResponse):
        return asker
    owner, visitor = asker
    author = visitor or owner.slack_id
    ts = req.query_params.get("ts", "")
    ticket = (
        await Ticket.objects()
        .where((Ticket.msg_ts == ts) & (Ticket.opened_by.slack_id == author))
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
                "event_payload": {"source_user_id": author},
            }
            reply_ts = await post_to_help(
                owner=owner,
                visitor=visitor,
                text=text,
                name=name,
                metadata=metadata,
                thread_ts=ticket.msg_ts,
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
    return JSONResponse([message_to_json(m, author) for m in res.get("messages") or []])
