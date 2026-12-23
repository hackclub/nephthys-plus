# Turns resolved tickets into knowledge base proposals.
#
# When a ticket is resolved, the thread goes to the AI, which decides whether
# it holds an answer worth keeping and, if so, writes it up as a general
# question and answer. That becomes a proposal from Nephthys itself (the
# knowledge base's ingest grant), which helpers review in the approval channel
# like any other. A backfill's proposals aren't posted there one by one, since a
# big run would flood it: they wait in the Knowledge tab's review queue, and
# whoever started it gets a DM at the end. The thread's link is the proposal's
# reference, so a ticket that is reopened and resolved again isn't proposed
# twice, and the knowledge base turns away anything that repeats an entry or a
# pending proposal.
import asyncio
import json
import logging
import re
from typing import Any

from openai import OpenAIError
from slack_sdk.errors import SlackApiError

from nephthys.database.enums import TicketStatus
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.utils import knowledge as kb
from nephthys.utils.ai import ai_client
from nephthys.utils.ai import provider_routing
from nephthys.utils.env import env

MAX_MESSAGE_CHARS = 2000
MAX_THREAD_CHARS = 20000
MAX_QUESTION_CHARS = 300
MAX_ANSWER_CHARS = 3000
SIMILAR_ENTRIES = 5
# A burst of closes (the stale-ticket sweep) shouldn't fire dozens of AI calls at once
_limit = asyncio.Semaphore(2)
_tasks: set[asyncio.Task] = set()
# A message containing this is left out of what the AI reads. In the question
# itself, it keeps the whole ticket out of the knowledge base
SKIP_MARKER = "##"

# Replies that only manage the thread say nothing about the answer
HOUSEKEEPING = re.compile(
    r"^\s*\?\w+\s*$|marked as resolved|since you last responded|has this been solved"
    r"|did (you|u) get (your|ur) answer|please (thread|keep everything)"
    r"|thread your messages",
    re.IGNORECASE,
)

SYSTEM_PROMPT = """You help build a knowledge base for Hack Club's support team from \
resolved support threads.

You get one thread: the question someone asked, then the replies, each marked \
as from the poster, a helper (Hack Club staff or volunteer) or a community member.

Decide whether the thread contains an answer other people asking a similar \
question would also find useful. It does NOT when:
- the answer only applies to this one person (their account, their order, \
their project, a manual fix a helper did for them, "I've DMed you", "fixed it \
on our end")
- nobody actually answered, or the answer was a guess, or the poster said it \
didn't work
- it's chatter, a test, or a question about something that has since changed \
and the thread says so
- the answer is only true for now and will likely be wrong soon (an outage, a \
delay, current stock, a queue, a one-off event)

Only keep answers that are unlikely to change. If a lasting answer has a part \
that is likely to change (dates, deadlines, limits, prices, whether something \
is open or available, a program's rules), say in the answer that this part may \
change and where to check, if the thread says where.

If it does, first generalise it. Replace this poster's specifics (their \
project, device, amounts, dates, usernames, order) with the general case the \
helpers' answer covers, as long as the thread shows the answer holds in \
general. If it only holds for their specifics, it is not reusable. Then write \
it up as a knowledge base entry:
- question: how anyone in the same situation would ask it, general and short \
(one sentence, no names, no details only this poster has)
- answer: what helpers said, as clear standalone instructions for any such \
person, not a reply to this poster. Use only what is in the thread; never add \
facts, links or steps that aren't there. Keep links that were given. No names, usernames, emails or other personal details. \
Plain text, short paragraphs or a short list, at most 1200 characters.

Prefer what helpers said over community members when they disagree.

You may also get existing entries, each with an id and whether it can be \
edited. Every entry answers one question and no two entries answer the same \
one. If the thread's answer belongs in an existing editable entry (the same \
question, or the same topic), reply with an update: its id and the whole entry \
rewritten to also cover what the thread adds, keeping what is still true in \
it. If an existing entry, editable or not, already covers the answer fully, it \
is not reusable. Only create a new entry when none covers the same question. \
Keep one topic per entry: never mix unrelated questions in one answer, and \
when a neighbouring entry could be confused with it, say in the answer what \
it covers and what it doesn't.

Reply with JSON only, no other text:
{"reusable": true, "action": "create", "question": "...", "answer": "..."}
or
{"reusable": true, "action": "update", "entry_id": 123, "question": "...", "answer": "..."}
or
{"reusable": false, "reason": "..."}"""


def schedule(ticket_id: int) -> None:
    """Distill a ticket in the background; resolving doesn't wait for it."""
    if not enabled():
        return
    task = asyncio.create_task(_run(ticket_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def enabled() -> bool:
    return bool(env.kb_distill and kb.enabled() and ai_client)


async def _run(ticket_id: int) -> None:
    async with _limit:
        try:
            await distill(ticket_id)
        except Exception:
            logging.exception(f"Couldn't distill ticket {ticket_id}")


_backfilling = False
# Starts the note of every proposal a backfill makes, which is how the
# approval channel knows to leave it out
BACKFILL_NOTE = "From a past ticket: "


def is_backfill(proposal: dict[str, Any]) -> bool:
    """Whether Nephthys proposed it during a backfill."""
    return (
        not proposal.get("proposed_by")
        and proposal.get("origin") == "conversation"
        and (proposal.get("note") or "").startswith(BACKFILL_NOTE)
    )


def start_backfill(user_id: str, limit: int | None) -> bool:
    """Backfills in the background. False if one is already running."""
    global _backfilling
    if _backfilling:
        return False
    _backfilling = True
    task = asyncio.create_task(backfill(user_id, limit))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


async def backfill(user_id: str, limit: int | None) -> None:
    """Distills the most recent resolved tickets (all with no limit), then DMs
    whoever asked. Its proposals wait in the review queue."""
    global _backfilling
    checked = proposed = failed = 0
    stopped = ""
    try:
        query = (
            Ticket.select(Ticket.id)
            .where(Ticket.status == TicketStatus.CLOSED)
            .order_by(Ticket.created_at, ascending=False)
        )
        tickets = await (query if limit is None else query.limit(limit))
        for ticket in tickets:
            async with _limit:
                result = await _backfill_one(ticket["id"])
            checked += 1
            proposed += result == "proposed"
            failed += result in ("failed", "ai failed", "unreachable")
            if result in ("forbidden", "no space"):
                stopped = " Stopped early: Nephthys needs the ingest grant."
                break
    except Exception:
        logging.exception("Knowledge base backfill failed")
        stopped = " Stopped early because of an error."
    finally:
        _backfilling = False
    await env.slack_client.chat_postMessage(
        channel=user_id,
        text=f"Knowledge base backfill finished: {checked} tickets checked, "
        f"{proposed} proposed, {failed} failed.{stopped} "
        "The proposals are waiting for review in the Knowledge tab.",
    )


async def _backfill_one(ticket_id: int) -> str:
    for _ in range(3):
        try:
            return await distill(ticket_id, backfill=True)
        except SlackApiError as e:
            if e.response.get("error") != "ratelimited":
                break
            await asyncio.sleep(int(e.response.headers.get("Retry-After", 30)))
        except Exception:
            logging.exception(f"Couldn't distill ticket {ticket_id}")
            break
    return "failed"


async def distill(ticket_id: int, backfill: bool = False) -> str:
    """Proposes what the ticket's thread taught, if anything. Returns what
    happened, for logs and tests."""
    from nephthys.actions.resolve import is_junk_post

    ticket = (
        await Ticket.objects(Ticket.opened_by).where(Ticket.id == ticket_id).first()
    )
    if ticket is None or ticket.status != TicketStatus.CLOSED:
        return "not closed"
    if is_junk_post(ticket.description):
        return "junk"
    if SKIP_MARKER in (ticket.description or ""):
        return "skipped"
    thread = await read_thread(ticket)
    if thread is None:
        return "no answer"
    entries = await similar_entries(ticket)
    result = await ask_ai(thread, entries)
    if result is None:
        return "ai failed"
    if not result.get("reusable"):
        logging.info(f"Ticket {ticket_id} not proposed: {result.get('reason')}")
        return "not reusable"
    question = clean(result.get("question"), MAX_QUESTION_CHARS)
    answer = clean(result.get("answer"), MAX_ANSWER_CHARS)
    if not question or not answer:
        return "ai failed"
    entry_id = None
    if result.get("action") == "update":
        entry_id = result.get("entry_id")
        if entry_id not in {e["id"] for e in entries if is_editable(e)}:
            return "not reusable"
    return await propose(ticket, question, answer, backfill, entry_id)


def is_editable(entry: dict[str, Any]) -> bool:
    return entry.get("origin") == "conversation"


async def similar_entries(ticket: Ticket) -> list[dict[str, Any]]:
    try:
        space = await kb.ingest_space()
        if not space:
            return []
        return await kb.search(
            None,
            space,
            f"{ticket.title or ''}\n{ticket.description}"[:4000],
            k=SIMILAR_ENTRIES,
        )
    except kb.KBError as e:
        logging.warning(f"Couldn't look for similar entries: {e}")
        return []


def entries_text(entries: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        f"[entry {e['id']}, {'can be edited' if is_editable(e) else 'cannot be edited'}]\n"
        f"Question: {e['question']}\nAnswer: {e['answer']}"
        for e in entries
    )


def clean(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:limit].rstrip() if value else None


async def read_thread(ticket: Ticket) -> str | None:
    """The thread as text for the AI, or None if nobody but the poster
    replied. Bots don't count, except Nephthys macros a helper sent."""
    replies = await env.slack_client.conversations_replies(
        channel=env.slack_help_channel,
        ts=ticket.msg_ts,
        include_all_metadata=True,
        limit=200,
    )
    messages = (replies.get("messages") or [])[1:]
    poster = ticket.opened_by.slack_id
    lines: list[tuple[str, str]] = []
    for msg in messages:
        metadata = msg.get("metadata") or {}
        if metadata.get("event_type") == "nephthys_macro_reply":
            author = (metadata.get("event_payload") or {}).get("source_user_id")
        elif msg.get("bot_id") or msg.get("subtype"):
            continue
        else:
            author = msg.get("user")
        text = (msg.get("text") or "").strip()
        if not author or not text or HOUSEKEEPING.search(text):
            continue
        if SKIP_MARKER in text:
            continue
        lines.append((author, text))
    others = {a for a, _ in lines} - {poster}
    if not others:
        return None
    helpers = {
        u.slack_id
        for u in await User.objects().where(
            User.slack_id.is_in(list(others)) & (User.helper == True)  # noqa: E712
        )
    }

    def role(author: str) -> str:
        if author == poster:
            return "poster"
        return "helper" if author in helpers else "community member"

    names: dict[str, str] = {}
    for author, _ in lines:
        if author != poster and author not in names:
            names[author] = f"{role(author)} {len(names) + 1}"
    names[poster] = "poster"

    parts = [
        f"Question (title: {ticket.title or 'none'}):\n{clip(_mentions(ticket.description, names))}"
    ]
    for author, text in lines:
        parts.append(f"[{names[author]}]: {clip(_mentions(text, names))}")
    body = "\n\n".join(parts)
    return body[:MAX_THREAD_CHARS]


def _mentions(text: str, names: dict[str, str]) -> str:
    """<@U123> becomes the person's role, so names never reach the answer, and
    group pings are dropped."""
    text = re.sub(
        r"<!(subteam\^\w+|channel|here|everyone)(\|[^>]*)?>", "(a group)", text
    )
    return re.sub(
        r"<@([A-Z0-9]+)(\|[^>]*)?>",
        lambda m: f"({names.get(m.group(1), 'someone')})",
        text,
    )


def clip(text: str) -> str:
    return text if len(text) <= MAX_MESSAGE_CHARS else text[:MAX_MESSAGE_CHARS] + "…"


async def ask_ai(
    thread: str, entries: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    if ai_client is None:
        return None
    if entries:
        thread += "\n\nExisting entries:\n\n" + entries_text(entries)
    from nephthys.events.message_creation import AI_TOKENS

    model = env.ai_distill_model
    try:
        response = await ai_client.chat.completions.create(
            model=model,
            reasoning_effort="low",
            extra_body=provider_routing(model),
            max_completion_tokens=4000,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": thread},
            ],
        )
    except OpenAIError as e:
        logging.error(f"Distilling a ticket failed: {e}")
        return None
    if response.usage:
        AI_TOKENS.labels(task="kb_distill", type="input", model=model).inc(
            response.usage.prompt_tokens
        )
        AI_TOKENS.labels(task="kb_distill", type="output", model=model).inc(
            response.usage.completion_tokens
        )
    content = response.choices[0].message.content if response.choices else None
    return parse_json(content)


def parse_json(content: str | None) -> dict[str, Any] | None:
    """The JSON object in the reply, even wrapped in a code fence or prose."""
    if not content:
        return None
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(content[start : end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def propose(
    ticket: Ticket,
    question: str,
    answer: str,
    backfill: bool = False,
    entry_id: int | None = None,
) -> str:
    try:
        space = await kb.ingest_space()
        if not space:
            logging.warning(
                "Nephthys has no space with the ingest grant to propose into"
            )
            return "no space"
        link = await env.slack_client.chat_getPermalink(
            channel=env.slack_help_channel, message_ts=ticket.msg_ts
        )
        proposal = await kb.request(
            "POST",
            f"/v1/spaces/{space}/proposals",
            json={
                "kind": "create" if entry_id is None else "update",
                "entry_id": entry_id,
                "question": question,
                "answer": answer,
                "origin": "conversation",
                "reference": link["permalink"],
                "note": (BACKFILL_NOTE if backfill else "From a resolved ticket: ")
                + _mentions(ticket.title or clip(ticket.description)[:200], {}),
            },
        )
    except kb.KBError as e:
        if e.error in ("duplicate", "duplicate_proposal", "already_proposed"):
            logging.info(f"Ticket {ticket.id} not proposed: {e.error}")
            return e.error
        if e.error == "forbidden":
            logging.warning(
                "Nephthys needs the ingest grant to propose from resolved tickets"
            )
        else:
            logging.error(f"Couldn't propose ticket {ticket.id}: {e}")
        return e.error
    logging.info(f"Ticket {ticket.id} proposed as proposal {proposal['id']} in {space}")
    return "proposed"
