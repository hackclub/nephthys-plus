import logging
from dataclasses import dataclass
from typing import Any

from slack_sdk.errors import SlackApiError
from starlette.requests import Request
from starlette.responses import JSONResponse

from nephthys.api.auth import request_api_key
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.macros.forward import FORWARD_EVENT_TYPE
from nephthys.utils import helper_oauth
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


# Slack's answers when a stored user token is no good any more
DEAD_TOKEN_ERRORS = ("token_revoked", "invalid_auth", "account_inactive")


@dataclass
class Asker:
    owner: User
    visitor: str | None  # Slack ID vouched for by Hack Club Auth
    send_as_me: bool

    @property
    def author(self) -> str:
        return self.visitor or self.owner.slack_id


async def who_is_asking(req: Request) -> Asker | JSONResponse:
    key = await request_api_key(req)
    owner = None
    if key:
        owner = await User.objects().where(User.id == key.user).first()
    if not key or not owner:
        return JSONResponse({"error": "api_key_required"}, status_code=401)
    try:
        visitor = await visitor_slack_id(req)
    except BadVisitorToken:
        return JSONResponse({"error": "invalid_hca_token"}, status_code=401)
    return Asker(owner=owner, visitor=visitor, send_as_me=key.send_as_me)


async def post_as_them(asker: Asker, text: str, metadata: dict, thread_ts: str | None):
    """Posts with the author's own Slack token. None if they haven't connected
    Slack, their token died, or they aren't in the help channel."""
    token = env.helper_oauth and await helper_oauth.get_token(asker.author)
    if not token:
        return None
    try:
        res = await env.slack_client.chat_postMessage(
            token=token,
            channel=env.slack_help_channel,
            thread_ts=thread_ts,
            text=text,
            # Keeps the ticket attributed to them even if Slack tags the post with our app
            metadata=metadata,
        )
    except SlackApiError as e:
        error = e.response.get("error")
        if error in DEAD_TOKEN_ERRORS:
            await helper_oauth.forget_token(asker.author)
        elif error != "not_in_channel":
            raise
        logging.info(f"Falling back to the bot for <@{asker.author}>: {error}")
        return None
    return sent_ts(res)


async def post_to_help(
    asker: Asker,
    text: str,
    name: str | None,
    metadata: dict,
    thread_ts: str | None = None,
) -> tuple[str, str]:
    """Posts for the author and returns (ts, "user" or "bot").

    "user": a real message from them, when the key says so and they've connected Slack.
    "bot": the bot wearing their Slack name and picture, and the question @-mentions
    them so Slack notifies them of replies. A website relaying an anonymous visitor
    (name set, no HCA token) posts as "<name> via <key owner>" instead.
    """
    text = slack_escape(text)
    if asker.send_as_me:
        ts = await post_as_them(asker, text, metadata, thread_ts)
        if ts:
            return ts, "user"

    if name and not asker.visitor:
        profile = await get_user_profile(asker.owner.slack_id)
        # The key owner's name stays visible, so helpers know who's accountable for the website
        username = f"{name} via {profile.display_name()}"
    else:
        profile = await get_user_profile(asker.author)
        username = profile.display_name()
        if not thread_ts:
            text += f"\n\n_<@{asker.author}> {await where_from(asker)}_"
    res = await env.slack_client.chat_postMessage(
        channel=env.slack_help_channel,
        thread_ts=thread_ts,
        text=text,
        username=username,
        icon_url=profile.profile_pic_512x(),
        metadata=metadata,
    )
    return sent_ts(res), "bot"


def sent_ts(res: Any) -> str:
    ts = res["ts"]
    if not isinstance(ts, str):
        raise ValueError("Slack did not return a message timestamp")
    return ts


async def where_from(asker: Asker) -> str:
    if not asker.visitor:
        return "asked this through the Nephthys API"
    site_owner = await get_user_profile(asker.owner.slack_id)
    return f"asked this on {site_owner.display_name()}'s website"


async def create_ticket(req: Request):
    """Posts a question to the help channel for the visitor (if the website sent
    their Hack Club Auth token) or the API key's owner.

    The ticket itself is made by the usual message handler (the forward
    metadata makes it accept a bot message), so it may take a few seconds to
    show up in /api/ticket?ts=.
    """
    asker = await who_is_asking(req)
    if isinstance(asker, JSONResponse):
        return asker
    body = await read_body(req)
    if body is None:
        return JSONResponse({"error": "missing_text"}, status_code=400)
    text, name = body
    metadata = {
        "event_type": FORWARD_EVENT_TYPE,
        "event_payload": {"source_user_id": asker.author, "ticket": True},
    }
    try:
        ts, sent_as = await post_to_help(asker, text, name, metadata)
    except SlackApiError as e:
        logging.warning(f"Couldn't post web ticket owner_id={asker.owner.id}: {e}")
        return JSONResponse({"error": "slack_error"}, status_code=502)
    return JSONResponse({"ts": ts, "sent_as": sent_as}, status_code=201)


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
    author = asker.author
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
            reply_ts, sent_as = await post_to_help(
                asker, text, name, metadata, thread_ts=ticket.msg_ts
            )
            return JSONResponse({"ts": reply_ts, "sent_as": sent_as}, status_code=201)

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
