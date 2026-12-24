import asyncio
import ipaddress
import json
import logging
import re
from datetime import datetime
from datetime import UTC
from typing import Any
from typing import cast
from urllib.parse import urljoin
from urllib.parse import urlparse

import aiohttp
from openai import omit
from openai import OpenAIError
from openai.types.chat import ChatCompletionMessageParam
from openai.types.chat import ChatCompletionToolParam
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.database.tables import Ticket
from nephthys.utils import faq
from nephthys.utils.ai import ai_client
from nephthys.utils.ai import provider_routing
from nephthys.utils.env import env

WORKSPACE_URL = "https://hackclub.slack.com"
PROGRAMS_API = "https://events-api.hackclub.dev/api/programs"
PROGRAMS_LIMIT = 60
MAX_TOOL_ROUNDS = 8
# Slack allows each user about 10 searches a minute
MAX_SEARCHES = 6
MAX_OUTPUT_TOKENS = 1500

HELP_CHANNELS = """\
Identity (ID verification, Hack Club Auth): <#C092833JXKK>
YSWS organizing (organizing or drafting events): <#C0A4GF56ZRD>
Hackatime (tracking coding time): <#C0AFG0XGGMP> (for fraud see Fraud Department)
HCB: <#CN523HLKW> (for grant support use your event's own help channel)
Nest (Hack Club run server): <#C097AL5AUH0>
Lapse (tracking time by recording your screen): <#C09NVLWU61E>
Hack Club AI (free AI/LLM models): <#C0BDLT68ENN>
Hackathon organization help (independent hackathons): <#C03QSGGCJN7>
Clubs (running your own clubs): <#C02PA5G01ND>
Hack Club CDN (file hosting): DM @nora
Fire Department (moderation): to report content message {{U07K4TS9HQE|fire department}}; general questions <#C0707TCFG7J>
Hack Club Minecraft server: <#CD1JSG9UK> (moderation concerns: ping the @minecraft-admins group)
Code related questions: <#C0EA9S0A0>
Hack Club Spaces (online IDE): <#C08D0UDBSLX>
Fraud Department (investigates Hackatime activity): if your account was flagged see https://fraud.land and message {{U091HC53CE8|fraud squad}}"""

SYSTEM_PROMPT = """You are the help bot answering a member's question in a help-ticket thread. A human helper reviews every ticket afterwards, so be genuinely useful but never guess. Today is {TODAY}.

The question is the message labelled QUESTION. Later messages are follow-ups. The member is already asking in <#{HELP_CHANNEL}>, never tell them to ask there.

How to answer:
1. Start with the FAQ and help channels below. For identity verification, fraud, money/grants, or anything with its own program or team channel, don't guess the details: say who handles it and point to the channel with <#CHANNEL_ID>. That is often the whole answer.
2. Otherwise search_messages. Use short keyword queries (2-4 words, not sentences) and try at least 3 different keyword sets before giving up, running independent searches in the same step. Answers usually sit in the replies, so call read_thread on a promising result before relying on it. Trust helper and staff replies and official pages over casual chat, and prefer recent messages (check "date"). If your only source is months old, say so instead of presenting it as current.
3. Lead with the answer in at most 3 short sentences, addressed to the member. No preamble such as "Based on past answers".
4. If the question is too vague to answer, ask for the one thing you need (which program, the exact error text, a screenshot) instead of guessing. If the member never named a program, ask which one rather than answering for several. When you ask, end by telling them to reply in the thread and then press "BETA ask AI again" under your message.
5. If you can't find a reliable answer, say so in one sentence and point to the most relevant channel. Never pad with tangential facts, and never state a rule you didn't see confirmed. Never say a program has stopped, ended, or changed, and never give a date, price or amount, unless a message you cite says so; otherwise leave it out or say it is a guess.
6. Cite at most 2 sources, only ones that directly support what you say: "(<{permalink}|view message>)", copying "permalink" exactly. Never type, build or edit a URL yourself: if a source has no permalink, cite it without a link. Name the author only when who said it matters. For bookmarks, canvases, FAQ and web pages cite the title and exact URL.
7. Mention channels ONLY as the proper channel token <#CHANNEL_ID>, copied exactly from the lists or tool results (never the plain name, never "#name"). Mention users ONLY as {{USER_ID|name}}, copied exactly as you saw them (never <@...>).
8. Before naming a program as something to join or use, check it with search_programs. Only recommend programs that are active or upcoming. If it has ended, say so and don't present it as an option.
9. A program or product name you don't recognize is not a typo and may be newer than you: search that exact name before answering, and never answer about the nearest thing you do know.
10. Never give instructions for fraud, abuse, or anything harmful.

Help channels:
{HELP_CHANNELS}

FAQ:
{FAQ}

Helper macros (canned replies helpers send; these are configured for THIS program only, and some like ?shipwrights apply only to programs with project shipping or certification, so only reference a macro when it fits the question):
{MACROS}
"""

TOOLS: list[ChatCompletionToolParam] = [
    {
        "type": "function",
        "function": {
            "name": "search_messages",
            "description": "Keyword search over public Slack messages, by relevance. Use 2-4 keywords, not a sentence. Each result has a date, the channel_id and thread_ts to pass to read_thread.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_thread",
            "description": "Read the replies in a public channel thread. Search results only show one message; the answer is usually in the replies.",
            "parameters": {
                "type": "object",
                "properties": {
                    "channel_id": {"type": "string"},
                    "thread_ts": {"type": "string"},
                },
                "required": ["channel_id", "thread_ts"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_channel_bookmarks",
            "description": "List the bookmarks (tabs) of a channel, e.g. its FAQ links.",
            "parameters": {
                "type": "object",
                "properties": {"channel_id": {"type": "string"}},
                "required": ["channel_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_canvas",
            "description": "Read a Slack canvas (e.g. an FAQ) by file ID.",
            "parameters": {
                "type": "object",
                "properties": {"file_id": {"type": "string"}},
                "required": ["file_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_programs",
            "description": 'Look up Hack Club YSWS programs with their start/end dates, website and status (active, upcoming or ended). Filter by status and/or a name substring. Results are newest first (by start date) and capped; check "total" and "note" for how many were left out.',
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["active", "upcoming", "ended", "all"],
                    },
                    "name": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_web_page",
            "description": "Fetch the text of a public web page (e.g. an FAQ or docs site).",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
]

NO_SEARCH = "\nsearch_messages is not available here: in step 2 use search_past_tickets instead, then read_thread on a promising result."
# Slack errors that will not go away by searching again
SEARCH_UNUSABLE = {
    "missing_scope",
    "invalid_action_token",
    "access_denied",
    "restricted_action",
    "not_allowed_token_type",
    "feature_not_enabled",
}
PAST_TICKETS_TOOL: ChatCompletionToolParam = {
    "type": "function",
    "function": {
        "name": "search_past_tickets",
        "description": "Find earlier questions asked in this help channel that contain all the keywords. Use 1-3 keywords. Call read_thread on a result to see its answer.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


def available_tools(can_search: bool) -> list[ChatCompletionToolParam]:
    if can_search:
        return TOOLS
    others = [t for t in TOOLS if t["function"]["name"] != "search_messages"]
    return [PAST_TICKETS_TOOL, *others]


FAQ_CHANNEL = re.compile(r"#(C[A-Z0-9]{8,})")
USER_TOKEN = r"\{\{([UW][A-Z0-9]{8,11})(?:\|([^}]*))?\}\}"
_user_cache: dict[str, tuple[str, bool]] = {}


def _date(ts: str | None) -> str | None:
    return datetime.fromtimestamp(float(ts), UTC).strftime("%Y-%m-%d") if ts else None


def _context(context: dict[str, Any]) -> list[dict[str, str]]:
    """The messages either side of a search hit, from the same thread if in one."""
    nearby = (context.get("before") or [])[-2:] + (context.get("after") or [])[:3]
    return [
        {
            "author": (
                f"{{{{{m['user_id']}|user}}}}" if m.get("user_id") else "unknown"
            ),
            "text": (m.get("text") or "")[:300],
        }
        for m in nearby
    ]


def _strip_html(raw: str, limit: int) -> str:
    raw = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", "", raw, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)).strip()[:limit]


async def _is_public_host(host: str) -> bool:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
        return all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
    except (OSError, ValueError):
        return False


async def _fetch_text(url: str, headers: dict[str, str] | None = None) -> str:
    for _ in range(4):
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return "Error: only http(s) URLs are supported"
        if not await _is_public_host(parsed.hostname):
            return "Error: refusing to fetch a non-public host"
        async with env.session.get(
            url,
            headers=headers,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as res:
            if res.status in (301, 302, 303, 307, 308) and res.headers.get("Location"):
                url = urljoin(url, res.headers["Location"])
                continue
            if res.status != 200:
                return f"Error fetching page: status {res.status}"
            return _strip_html(await res.text(errors="ignore"), 12000)
    return "Error: too many redirects"


async def search_programs(status: str = "all", name: str = "") -> Any:
    path = "" if status == "all" else f"/{status}"
    async with env.session.get(
        PROGRAMS_API + path, timeout=aiohttp.ClientTimeout(total=10)
    ) as res:
        if res.status != 200:
            return {"error": f"programs API returned status {res.status}"}
        data = (await res.json()).get("data", [])
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    results = []
    for p in data:
        if name and name.lower() not in (p.get("Name") or "").lower():
            continue
        start, end = p.get("Start Date"), p.get("End Date")
        if end and end < today:
            state = "ended"
        elif start and start > today:
            state = "upcoming"
        else:
            state = "active"
        results.append(
            {
                "name": p.get("Name"),
                "status": state,
                "start": start,
                "end": end,
                "website": p.get("Website URL"),
            }
        )
    results.sort(key=lambda r: r["start"] or "", reverse=True)
    shown = results[:PROGRAMS_LIMIT]
    out: dict[str, Any] = {"total": len(results), "programs": shown}
    if len(results) > len(shown):
        logging.warning(
            f"search_programs(status={status!r}, name={name!r}) matched "
            f"{len(results)} programs, over the cap of {PROGRAMS_LIMIT}; "
            f"{len(results) - len(shown)} left out"
        )
        out["note"] = (
            f"Only the {len(shown)} newest of {len(results)} matches are shown. "
            "Filter by name or status to see the rest."
        )
    return out


class _Run:
    def __init__(self, action_token: str | None = None):
        # Lets the bot token search. Only events that mention the bot carry one
        self.action_token = action_token
        self.can_search = bool(action_token or env.slack_user_token)
        self.searches = 0
        self.channels: dict[str, str] = {}

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        try:
            if name == "read_web_page":
                return {"content": await _fetch_text(args["url"])}
            if name == "search_programs":
                return await search_programs(
                    args.get("status") or "all", args.get("name") or ""
                )
            if name == "search_messages":
                if self.searches >= MAX_SEARCHES:
                    return {"error": "search limit reached, answer with what you have"}
                self.searches += 1
                return await self.search_messages(args["query"])
            if name == "search_past_tickets":
                return await self.search_past_tickets(args["query"])
            if name == "read_thread":
                return await self.read_thread(args["channel_id"], args["thread_ts"])
            if name == "list_channel_bookmarks":
                if not await self.is_public_channel(args["channel_id"]):
                    return {"error": "that channel is not public"}
                res = await env.slack_client.bookmarks_list(
                    channel_id=args["channel_id"]
                )
                return [
                    {"title": b.get("title"), "link": b.get("link")}
                    for b in res.get("bookmarks", [])
                ]
            if name == "read_canvas":
                info = await env.slack_client.files_info(file=args["file_id"])
                f = info.get("file", {})
                # A token can open private files shared with it, so only public ones
                if not f.get("is_public"):
                    return {"error": "that canvas is not public"}
                url = f.get("url_private_download") or f.get("url_private")
                text = ""
                if url:
                    text = await _fetch_text(
                        url, {"Authorization": f"Bearer {env.slack_bot_token}"}
                    )
                return {
                    "title": f.get("title"),
                    "content": text or str(f.get("content", ""))[:12000],
                }
        except (
            SlackApiError,
            aiohttp.ClientError,
            TimeoutError,
            KeyError,
        ) as e:
            logging.warning(f"AI help tool {name} failed: {e!r}")
            if (
                name == "search_messages"
                and isinstance(e, SlackApiError)
                and e.response["error"] in SEARCH_UNUSABLE
            ):
                self.can_search = False
                return {"error": "message search is unavailable, use past tickets"}
            return {"error": f"{name} failed: {e}"}
        return {"error": f"unknown tool {name}"}

    async def search_messages(self, query: str) -> Any:
        # Public channels only. The bot token needs an action_token, which button
        # clicks don't carry, so those fall back to the optional user token
        auth: dict[str, Any] = {}
        if self.action_token:
            client = env.slack_client
            auth["action_token"] = self.action_token
        else:
            client = AsyncWebClient(token=env.slack_user_token)
        res = await client.api_call(
            "assistant.search.context",
            json={
                **auth,
                "query": query,
                "channel_types": ["public_channel"],
                "content_types": ["messages"],
                "include_bots": True,
                # Lets the model see replies in channels the bot isn't in
                "include_context_messages": True,
                "limit": 10,
            },
        )
        results = []
        for m in res.get("results", {}).get("messages", []):
            channel_id = m.get("channel_id")
            if not channel_id:
                continue
            if m.get("channel_name"):
                self.channels[m["channel_name"]] = channel_id
            name = m.get("author_name") or "user"
            author = (
                f"{{{{{m['author_user_id']}|{name}}}}}"
                if m.get("author_user_id")
                else name
            )
            thread_ts = re.search(r"thread_ts=([\d.]+)", m.get("permalink") or "")
            results.append(
                {
                    "author": author,
                    "channel": f"<#{channel_id}>",
                    "channel_id": channel_id,
                    "thread_ts": m.get("thread_ts")
                    or (thread_ts[1] if thread_ts else m.get("message_ts")),
                    "date": _date(m.get("message_ts")),
                    "text": (m.get("content") or "")[:700],
                    "permalink": m.get("permalink"),
                    "context": _context(m.get("context_messages") or {}),
                }
            )
        return results or {"info": "No public messages found for that query."}

    async def search_past_tickets(self, query: str) -> Any:
        """Earlier help questions, from our own database. Needs no search scope."""
        words = [w for w in re.findall(r"\w+", query) if len(w) > 2][:6]
        if not words:
            return {"info": "Use a few keywords."}
        where = Ticket.description.ilike(f"%{words[0]}%")
        for word in words[1:]:
            where &= Ticket.description.ilike(f"%{word}%")
        rows = (
            await Ticket.select(Ticket.msg_ts, Ticket.description)
            .where(where)
            .order_by(Ticket.id, ascending=False)
            .limit(10)
        )
        channel_id = env.slack_help_channel
        return [
            {
                "channel_id": channel_id,
                "thread_ts": row["msg_ts"],
                "date": _date(row["msg_ts"]),
                "text": row["description"][:700],
                "permalink": f"{WORKSPACE_URL}/archives/{channel_id}/p{row['msg_ts'].replace('.', '')}",
            }
            for row in rows
        ] or {"info": "No earlier tickets match. Try fewer keywords."}

    async def is_public_channel(self, channel_id: str) -> bool:
        info = (await env.slack_client.conversations_info(channel=channel_id)).get(
            "channel"
        ) or {}
        if not info.get("is_channel") or info.get("is_private"):
            return False
        self.channels[info.get("name", channel_id)] = channel_id
        return True

    async def read_thread(self, channel_id: str, thread_ts: str) -> Any:
        if not await self.is_public_channel(channel_id):
            return {"error": "that channel is not public"}
        res = await env.slack_client.conversations_replies(
            channel=channel_id, ts=thread_ts, limit=25
        )
        return [
            {
                "author": (f"{{{{{m['user']}|user}}}}" if m.get("user") else "unknown"),
                "date": _date(m.get("ts")),
                "text": (m.get("text") or "")[:600],
                "permalink": f"{WORKSPACE_URL}/archives/{channel_id}/p{m['ts'].replace('.', '')}?thread_ts={thread_ts}",
            }
            for m in res.get("messages", [])
        ]

    async def render(self, text: str) -> str:
        text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
        text = re.sub(
            r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
            lambda m: f"<{m[2].replace('&', '&amp;')}|{m[1]}>",
            text,
        )

        text = re.sub(r"<@([UW][A-Z0-9]{8,11})(?:\|([^>]*))?>", r"{{\1|\2}}", text)
        text = re.sub(r"(?<![{\w])([UW][A-Z0-9]{8,11})\|([\w.\-]+)", r"{{\1|\2}}", text)
        text = re.sub(r"<@([^>|]+)>", r"@\1", text)

        for uid in {m[1] for m in re.finditer(USER_TOKEN, text)}:
            await self._load_user(uid)

        def user_sub(m: re.Match) -> str:
            uid = m[1]
            name, is_bot = _user_cache.get(uid, (m[2] or "user", False))
            if is_bot:
                return f"<@{uid}>"
            return f"<{WORKSPACE_URL}/team/{uid}|@{name}>"

        text = re.sub(USER_TOKEN, user_sub, text)
        text = re.sub(
            r"<https?://[^|>/]+/archives/([A-Z0-9]+)/(p\d+)([^|>]*)",
            lambda m: f"<{WORKSPACE_URL}/archives/{m[1]}/{m[2]}{m[3]}",
            text,
        )
        text = re.sub(
            r"<(https?://[^|>]+)",
            lambda m: "<" + re.sub(r"&(?!amp;)", "&amp;", m[1]),
            text,
        )
        return re.sub(
            r"(?<![\w<&/#])#([a-z0-9][a-z0-9_-]*)",
            lambda m: f"<#{self.channels[m[1]]}>" if m[1] in self.channels else m[0],
            text,
        )

    async def tokenize_mentions(self, text: str) -> str:
        for uid in {m[1] for m in re.finditer(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>", text)}:
            await self._load_user(uid)
        return re.sub(
            r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>",
            lambda m: f"{{{{{m[1]}|{_user_cache.get(m[1], ('user', False))[0]}}}}}",
            text,
        )

    async def _load_user(self, uid: str):
        if uid in _user_cache:
            return
        try:
            u = (await env.slack_client.users_info(user=uid)).get("user") or {}
            p = u.get("profile", {})
            name = (
                p.get("display_name") or p.get("real_name") or u.get("name") or "user"
            )
            _user_cache[uid] = (name, bool(u.get("is_bot")))
        except SlackApiError as e:
            logging.warning(f"AI help couldn't look up user {uid}: {e!r}")


def help_channels() -> str:
    events = ", ".join(f"{e.name} <#{e.channel_id}>" for e in faq.event_channels())
    if not events:
        return HELP_CHANNELS
    return f"{HELP_CHANNELS}\nProgram / event help channels: {events}"


def faq_knowledge() -> str:
    events = faq.events_entry()
    entries = []
    for e in faq.faq_entries:
        if e is not events:
            answer = FAQ_CHANNEL.sub(r"<#\1>", e.answer)
            entries.append(f"Q: {e.question}\nA: {answer}\n({faq.faq_section_url(e)})")
    return "\n\n".join(entries)[:12000] or "(none)"


async def macro_knowledge() -> str:
    from nephthys.database.tables import Macro as MacroTable
    from nephthys.macros import macros
    from nephthys.macros.types import ReplyMacro

    entries = [("hackatime", env.transcript.hackatime_macro)]
    entries += [
        (m.name, m.message)
        for m in macros
        if isinstance(m, ReplyMacro) and getattr(m, "message", None)
    ]
    custom = await MacroTable.select(MacroTable.name, MacroTable.message).where(
        MacroTable.program == env.program
    )
    entries += [(m["name"], m["message"]) for m in custom]
    lines = [
        f"?{name}: {message.replace('(user)', 'the user')}"
        for name, message in entries
        if message
    ]
    return "\n".join(lines)[:6000] or "(none)"


async def answer(channel: str, thread_ts: str, action_token: str | None = None) -> str:
    if not ai_client:
        raise RuntimeError("AI is not configured")
    from nephthys.events.message_creation import AI_TOKENS

    replies = await env.slack_client.conversations_replies(
        channel=channel, ts=thread_ts
    )
    thread = "\n\n".join(
        f"[{'QUESTION' if i == 0 else 'REPLY'} from {'<@' + m['user'] + '>' if m.get('user') else 'Bot'}]\n{m.get('text', '')}"
        for i, m in enumerate(replies.get("messages", []))
    )
    run = _Run(action_token)
    thread = await run.tokenize_mentions(thread)
    client = ai_client
    messages: list[ChatCompletionMessageParam] = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT.replace(
                "{TODAY}", datetime.now(UTC).strftime("%Y-%m-%d")
            )
            .replace("{HELP_CHANNEL}", env.slack_help_channel)
            .replace("{HELP_CHANNELS}", help_channels())
            .replace("{FAQ}", faq_knowledge())
            .replace("{MACROS}", await macro_knowledge())
            + ("" if run.can_search else NO_SEARCH),
        },
        {
            "role": "user",
            "content": f"Ticket thread:\n\n{thread}\n\nAnswer the question.",
        },
    ]
    model = env.ai_help_model

    async def complete(use_tools: bool):
        try:
            res = await client.chat.completions.create(
                model=model,
                messages=messages,
                max_completion_tokens=MAX_OUTPUT_TOKENS,
                reasoning_effort="medium",
                tools=available_tools(run.can_search) if use_tools else omit,
                extra_body=provider_routing(model),
            )
        except OpenAIError:
            logging.exception("AI help request failed")
            raise
        if res.usage:
            AI_TOKENS.labels(task="ai_help", type="input", model=model).inc(
                res.usage.prompt_tokens
            )
            AI_TOKENS.labels(task="ai_help", type="output", model=model).inc(
                res.usage.completion_tokens
            )
        return res.choices[0].message

    final = None
    for _ in range(MAX_TOOL_ROUNDS):
        msg = await complete(True)
        if not msg.tool_calls:
            final = msg.content
            break
        messages.append(
            cast(ChatCompletionMessageParam, msg.model_dump(exclude_none=True))
        )
        for call in msg.tool_calls:
            if call.type != "function":
                continue
            try:
                args = json.loads(call.function.arguments)
            except json.JSONDecodeError:
                args = {}
            result = await run.call_tool(call.function.name, args)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result)[:20000],
                }
            )
    if not final:
        final = (await complete(False)).content
    if not final:
        return "I couldn't find an answer to this, a helper will follow up."
    return await run.render(final.strip())
