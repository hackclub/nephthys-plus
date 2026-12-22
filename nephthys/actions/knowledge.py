# Slack side of the knowledge base: review messages in the approval channel, the
# buttons and modals behind them, and the "Add to knowledge base" shortcut.
#
# Every action calls the knowledge base acting as whoever clicked, so the
# knowledge base decides who may approve, propose or manage members; this file
# only turns its answers into Slack messages.
import json
import logging
from typing import Any

from slack_bolt.context.ack.async_ack import AsyncAck
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.database.tables import KbProposalMessage
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.utils import kb_distill
from nephthys.utils import knowledge as kb
from nephthys.utils.env import env
from nephthys.utils.knowledge import KBError
from nephthys.views import knowledge as views
from nephthys.views.home import AppHomeView

ERRORS = {
    "forbidden": "You can't do that in this space. Ask one of its admins.",
    "unknown_person": "You don't have access to the knowledge base yet. Ask an admin to add you.",
    "proposal_closed": "Someone already handled this proposal.",
    "proposal_not_found": "That proposal doesn't exist any more.",
    "entry_not_found": "That entry doesn't exist any more.",
    "managed_by_source": "That entry comes from a synced document (like the FAQ canvas). Change it there instead.",
    "entry_archived": "That entry has already been removed.",
    "unreachable": "The knowledge base isn't responding right now. Try again in a bit.",
    "not_configured": "The knowledge base isn't set up for this bot.",
    "space_not_found": "You don't have access to that space.",
    "invalid_body": "Something is too long. Keep the question under 1000 characters.",
}


def error_text(e: KBError) -> str:
    return ERRORS.get(e.error) or f"That didn't work ({e.error})."


# --- telling the user things ------------------------------------------------


async def tell(body: dict[str, Any], client: AsyncWebClient, text: str) -> None:
    """Shows a short message wherever the click came from."""
    user_id = body["user"]["id"]
    channel = (body.get("channel") or {}).get("id")
    container = body.get("container") or {}
    try:
        if channel:
            await client.chat_postEphemeral(channel=channel, user=user_id, text=text)
        elif (
            container.get("type") == "view"
            and body.get("view", {}).get("type") == "modal"
        ):
            await client.views_push(
                trigger_id=body["trigger_id"],
                view=views.message_modal("Knowledge", text),
            )
        else:
            await client.views_open(
                trigger_id=body["trigger_id"],
                view=views.message_modal("Knowledge", text),
            )
    except Exception:
        logging.exception("Couldn't show a knowledge base message")


async def refresh_home(client: AsyncWebClient, user_id: str) -> None:
    """Re-render the Knowledge tab, but only for someone who has it open."""
    from nephthys.events.app_home_opened import open_app_home

    user = await User.objects().where(User.slack_id == user_id).first()
    if user and user.app_home_last_view == AppHomeView.KNOWLEDGE.value:
        await open_app_home(AppHomeView.KNOWLEDGE, client, user_id)


# --- approval channel messages ---------------------------------------------------


async def as_applied(proposal: dict[str, Any]) -> dict[str, Any]:
    """An approved proposal with the entry's current text, so edits made when
    approving or afterwards show instead of what was first proposed."""
    entry_id = proposal.get("result_entry_id")
    if (
        proposal["status"] != "approved"
        or proposal["kind"] == "archive"
        or not entry_id
    ):
        return proposal
    try:
        entry = await kb.request(
            "GET", f"/v1/spaces/{proposal['space']}/entries/{entry_id}"
        )
    except KBError:
        return proposal
    return {
        **proposal,
        **{f: entry[f] for f in ("question", "answer", "url", "visibility")},
    }


async def show_proposal(proposal: dict[str, Any]) -> None:
    """Posts the proposal to the approval channel, or updates the message already
    there. Pending ones get review buttons; handled ones show the outcome."""
    client = env.slack_client
    proposal = await as_applied(proposal)
    blocks = views.proposal_blocks(
        proposal, review_buttons=proposal["status"] == "pending"
    )
    text = views.proposal_summary(proposal)
    existing = await (
        KbProposalMessage.objects()
        .where(
            (KbProposalMessage.space == proposal["space"])
            & (KbProposalMessage.proposal_id == proposal["id"])
        )
        .first()
    )
    if existing:
        # Handled is final and pending never changes, so a late or retried
        # pending event must not put the buttons back on a handled message
        if proposal["status"] == "pending":
            return
        await client.chat_update(
            channel=existing.channel_id, ts=existing.ts, text=text, blocks=blocks
        )
        return
    # Only pending proposals get a message: one that was never posted (like a
    # backfill's) gets none when it's handled either
    if proposal["status"] != "pending" or kb_distill.is_backfill(proposal):
        return
    res = await client.chat_postMessage(
        channel=env.slack_kb_channel, text=text, blocks=blocks, unfurl_links=False
    )
    await KbProposalMessage.insert(
        KbProposalMessage(
            space=proposal["space"],
            proposal_id=proposal["id"],
            channel_id=res["channel"],
            ts=res["ts"],
        )
    ).on_conflict(action="DO NOTHING")


async def tell_proposer(proposal: dict[str, Any]) -> None:
    proposer = kb.slack_id_of(proposal.get("proposed_by"))
    reviewer = kb.slack_id_of(proposal.get("reviewed_by"))
    if not proposer or proposer == reviewer:
        return
    outcome = (
        "approved :white_check_mark:"
        if proposal["status"] == "approved"
        else "rejected"
    )
    by = f" by <@{reviewer}>" if reviewer else ""
    text = f"Your knowledge base proposal was {outcome}{by}."
    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        *views.proposal_blocks(proposal, review_buttons=False)[1:],
    ]
    try:
        await env.slack_client.chat_postMessage(
            channel=proposer, text=text, blocks=blocks, unfurl_links=False
        )
    except Exception:
        logging.exception("Couldn't tell the proposer about their proposal")


async def handle_event(payload: dict[str, Any]) -> None:
    """A webhook delivery from the knowledge base."""
    proposal = (payload.get("data") or {}).get("proposal")
    if not proposal:
        return
    await show_proposal(proposal)
    if payload.get("type") in ("proposal.approved", "proposal.rejected"):
        await tell_proposer(proposal)


# --- review buttons ---------------------------------------------------------


async def _after_review(
    client: AsyncWebClient, user_id: str, proposal: dict[str, Any]
) -> None:
    # The webhook does this too; doing it now makes the click feel instant
    try:
        await show_proposal(proposal)
    except Exception:
        logging.exception("Couldn't update the proposal message")
    await refresh_home(client, user_id)


async def _can(user_id: str, space: str, permission: str) -> bool:
    return space in kb.spaces_with(await kb.me(user_id), permission)


async def approve_callback(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    await ack()
    user_id = body["user"]["id"]
    space, proposal_id = views.parse_value(body["actions"][0]["value"])
    try:
        proposal = await kb.approve(user_id, space, proposal_id)
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    await _after_review(client, user_id, proposal)


async def edit_callback(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    await ack()
    user_id = body["user"]["id"]
    space, proposal_id = views.parse_value(body["actions"][0]["value"])
    try:
        if not await _can(user_id, space, "review"):
            raise KBError(403, "forbidden")
        proposal = await kb.get_proposal(user_id, space, proposal_id)
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    if proposal["status"] != "pending":
        await tell(body, client, ERRORS["proposal_closed"])
        return
    await client.views_open(
        trigger_id=body["trigger_id"], view=views.edit_approve_modal(proposal)
    )


async def edit_approve_view(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    user_id = body["user"]["id"]
    space, proposal_id = views.parse_value(body["view"]["private_metadata"])
    values = body["view"]["state"]["values"]
    overrides = {
        "question": views.form_value(values, "question"),
        "answer": views.form_value(values, "answer"),
        "url": views.form_value(values, "url"),
        "visibility": views.form_value(values, "visibility"),
        "note": views.form_value(values, "note"),
    }
    # An emptied link means no link; other fields are required by the form
    overrides = {k: v for k, v in overrides.items() if v is not None or k == "url"}
    try:
        proposal = await kb.approve(user_id, space, proposal_id, overrides)
    except KBError as e:
        await ack(response_action="errors", errors={"note": error_text(e)})
        return
    await ack()
    await _after_review(client, user_id, proposal)


async def reject_callback(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    await ack()
    user_id = body["user"]["id"]
    space, proposal_id = views.parse_value(body["actions"][0]["value"])
    try:
        if not await _can(user_id, space, "review"):
            raise KBError(403, "forbidden")
        proposal = await kb.get_proposal(user_id, space, proposal_id)
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    await client.views_open(
        trigger_id=body["trigger_id"], view=views.reject_modal(proposal)
    )


async def reject_view(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    user_id = body["user"]["id"]
    space, proposal_id = views.parse_value(body["view"]["private_metadata"])
    note = views.form_value(body["view"]["state"]["values"], "note")
    try:
        proposal = await kb.reject(user_id, space, proposal_id, note)
    except KBError as e:
        await ack(response_action="errors", errors={"note": error_text(e)})
        return
    await ack()
    await _after_review(client, user_id, proposal)


async def withdraw_callback(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    await ack()
    user_id = body["user"]["id"]
    space, proposal_id = views.parse_value(body["actions"][0]["value"])
    try:
        proposal = await kb.withdraw(user_id, space, proposal_id)
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    await _after_review(client, user_id, proposal)


# --- approved entries --------------------------------------------------------


async def _approved_entry(user_id: str, value: str) -> tuple[dict, dict]:
    space, proposal_id = views.parse_value(value)
    proposal = await kb.get_proposal(user_id, space, proposal_id)
    entry_id = proposal.get("result_entry_id")
    if not entry_id:
        raise KBError(404, "entry_not_found")
    entry = await kb.get_entry(user_id, space, entry_id)
    if entry.get("status") == "archived":
        raise KBError(409, "entry_archived", "This entry has been deleted")
    return proposal, entry


async def _open_entry(
    body: dict[str, Any], client: AsyncWebClient, *, delete: bool
) -> None:
    """Reviewers get the change itself, anyone else who can propose gets the
    form to suggest it."""
    user_id = body["user"]["id"]
    value = body["actions"][0]["value"]
    space, _ = views.parse_value(value)
    try:
        if await _can(user_id, space, "review"):
            _, entry = await _approved_entry(user_id, value)
            view = views.entry_modal(entry, value, delete=delete)
        elif await _can(user_id, space, "propose"):
            _, entry = await _approved_entry(user_id, value)
            kind = "archive" if delete else "update"
            view = views.propose_modal([space], space, kind=kind, entry=entry)
        else:
            raise KBError(403, "forbidden")
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    await client.views_open(trigger_id=body["trigger_id"], view=view)


async def entry_edit_callback(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    await ack()
    await _open_entry(body, client, delete=False)


async def entry_delete_callback(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    await ack()
    await _open_entry(body, client, delete=True)


async def _mark_card(proposal: dict[str, Any], note: str, *, deleted: bool) -> None:
    existing = await (
        KbProposalMessage.objects()
        .where(
            (KbProposalMessage.space == proposal["space"])
            & (KbProposalMessage.proposal_id == proposal["id"])
        )
        .first()
    )
    if not existing:
        return
    if not deleted:
        proposal = await as_applied(proposal)
    blocks = views.proposal_blocks(proposal, review_buttons=False)
    if deleted:
        blocks = [b for b in blocks if b["type"] != "actions"]
    blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": note}})
    try:
        await env.slack_client.chat_update(
            channel=existing.channel_id,
            ts=existing.ts,
            text=views.proposal_summary(proposal),
            blocks=blocks,
        )
    except Exception:
        logging.exception("Couldn't update the proposal message")


async def entry_save_view(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    user_id = body["user"]["id"]
    values = body["view"]["state"]["values"]
    changes = {
        field: views.form_value(values, field)
        for field in ("question", "answer", "url", "visibility")
    }
    try:
        proposal, entry = await _approved_entry(
            user_id, body["view"]["private_metadata"]
        )
        entry = await kb.update_entry(user_id, proposal["space"], entry["id"], changes)
    except KBError as e:
        await ack(response_action="errors", errors={"question": error_text(e)})
        return
    await ack()
    await _mark_card(
        proposal,
        f":pencil2: Edited by <@{user_id}>",
        deleted=False,
    )


async def entry_delete_view(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    user_id = body["user"]["id"]
    try:
        proposal, entry = await _approved_entry(
            user_id, body["view"]["private_metadata"]
        )
        await kb.delete_entry(user_id, proposal["space"], entry["id"])
    except KBError as e:
        await tell(body, client, error_text(e))
        await ack()
        return
    await ack()
    await _mark_card(proposal, f":wastebasket: Deleted by <@{user_id}>", deleted=True)


# --- proposing --------------------------------------------------------------


async def _open_propose(
    body: dict[str, Any],
    client: AsyncWebClient,
    *,
    question: str | None = None,
    answer: str | None = None,
) -> None:
    user_id = body["user"]["id"]
    try:
        spaces = kb.spaces_with(await kb.me(user_id), "propose")
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    if not spaces:
        await tell(body, client, ERRORS["unknown_person"])
        return
    await client.views_open(
        trigger_id=body["trigger_id"],
        view=views.propose_modal(
            spaces, kb.default_space(spaces), question=question, answer=answer
        ),
    )


async def open_propose_callback(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    await ack()
    await _open_propose(body, client)


async def _ticket_question(
    channel: str, message: dict[str, Any], client: AsyncWebClient
) -> str | None:
    """For a reply in a help thread: the ticket's title, or the question asked."""
    thread_ts = message.get("thread_ts")
    if not thread_ts or thread_ts == message.get("ts"):
        return None
    ticket = await Ticket.objects().where(Ticket.msg_ts == thread_ts).first()
    if ticket and (ticket.title or ticket.description):
        return ticket.title or ticket.description
    try:
        replies = await client.conversations_replies(
            channel=channel, ts=thread_ts, limit=1
        )
        first = (replies.get("messages") or [{}])[0]
        return first.get("text")
    except Exception:
        logging.exception("Couldn't read the thread's question")
        return None


async def message_shortcut(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    """'Add to knowledge base' on any message: the message becomes the answer,
    and for a reply in a help thread, the thread's question becomes the question."""
    await ack()
    message = body.get("message") or {}
    channel = (body.get("channel") or {}).get("id", "")
    question = await _ticket_question(channel, message, client)
    # The shortcut's own body has no channel to post an ephemeral in reliably
    body = {**body, "channel": None}
    await _open_propose(body, client, question=question, answer=message.get("text"))


async def suggest_callback(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    """'Suggest a change / removing' on a search result."""
    await ack()
    user_id = body["user"]["id"]
    kind, space, entry_id = body["actions"][0]["selected_option"]["value"].split(":")
    try:
        entry = await kb.get_entry(user_id, space, int(entry_id))
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    await client.views_push(
        trigger_id=body["trigger_id"],
        view=views.propose_modal([space], space, kind=kind, entry=entry),
    )


async def propose_view(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    user_id = body["user"]["id"]
    metadata = json.loads(body["view"]["private_metadata"] or "{}")
    values = body["view"]["state"]["values"]
    kind = metadata.get("kind", "create")
    space = metadata.get("space") or views.form_value(values, "space")
    proposal: dict[str, Any] = {"kind": kind, "note": views.form_value(values, "note")}
    if metadata.get("entry_id"):
        proposal["entry_id"] = metadata["entry_id"]
    if kind != "archive":
        for field in ("question", "answer", "url", "visibility"):
            proposal[field] = views.form_value(values, field)
    try:
        created = await kb.propose(user_id, space, proposal)
    except KBError as e:
        await ack(response_action="errors", errors={"note": error_text(e)})
        return
    await ack(
        response_action="update",
        view=views.message_modal(
            "Sent for review",
            f"Thanks! Proposal ID {created['id']} is waiting for review in "
            f"`{views.esc(space)}`. You'll get a DM when it's reviewed.",
        ),
    )
    await refresh_home(client, user_id)


# --- search -----------------------------------------------------------------


async def open_search_callback(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    await ack()
    user_id = body["user"]["id"]
    try:
        spaces = kb.spaces_with(await kb.me(user_id), "read")
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    if not spaces:
        await tell(body, client, ERRORS["unknown_person"])
        return
    await client.views_open(
        trigger_id=body["trigger_id"],
        view=views.search_modal(spaces, kb.default_space(spaces)),
    )


async def search_view(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    user_id = body["user"]["id"]
    values = body["view"]["state"]["values"]
    space = views.form_value(values, "space")
    query = views.form_value(values, "query")
    try:
        me = await kb.me(user_id)
        results = await kb.search(user_id, space, query)
    except KBError as e:
        await ack(response_action="errors", errors={"query": error_text(e)})
        return
    await ack(
        response_action="update",
        view=views.search_modal(
            kb.spaces_with(me, "read"),
            space,
            query=query,
            results=results,
            can_propose=space in kb.spaces_with(me, "propose"),
        ),
    )


# --- backfill ---------------------------------------------------------------


async def _can_backfill(user_id: str) -> bool:
    space = await kb.ingest_space()
    return bool(space) and await _can(user_id, space, "manage")


async def open_backfill_callback(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    await ack()
    try:
        if not await _can_backfill(body["user"]["id"]):
            raise KBError(403, "forbidden")
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    await client.views_open(trigger_id=body["trigger_id"], view=views.backfill_modal())


async def backfill_view(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    user_id = body["user"]["id"]
    choice = views.form_value(body["view"]["state"]["values"], "limit")
    limit = None if choice == "all" else int(choice)
    try:
        if not await _can_backfill(user_id):
            raise KBError(403, "forbidden")
    except KBError as e:
        await ack(response_action="errors", errors={"limit": error_text(e)})
        return
    if not kb_distill.ai_client:
        await ack(
            response_action="errors", errors={"limit": "Backfill needs AI_API_KEY."}
        )
        return
    if not kb_distill.start_backfill(user_id, limit):
        await ack(
            response_action="errors", errors={"limit": "A backfill is already running."}
        )
        return
    await ack()


# --- members ----------------------------------------------------------------


async def open_members_callback(
    ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient
):
    await ack()
    user_id = body["user"]["id"]
    try:
        spaces = kb.spaces_with(await kb.me(user_id), "manage")
    except KBError as e:
        await tell(body, client, error_text(e))
        return
    if not spaces:
        await tell(body, client, ERRORS["forbidden"])
        return
    await client.views_open(
        trigger_id=body["trigger_id"],
        view=views.members_modal(spaces, kb.default_space(spaces)),
    )


async def members_view(ack: AsyncAck, body: dict[str, Any], client: AsyncWebClient):
    user_id = body["user"]["id"]
    values = body["view"]["state"]["values"]
    space = views.form_value(values, "space")
    role = views.form_value(values, "role")
    people = views.form_value(values, "users") or []
    if user_id in people and role != "admin":
        await ack(
            response_action="errors",
            errors={"users": "Ask another admin to change your own access."},
        )
        return
    failed = []
    for person in people:
        try:
            name = None
            try:
                info = await client.users_info(user=person)
                slack_user = info.get("user") or {}
                profile = slack_user.get("profile") or {}
                name = profile.get("display_name") or slack_user.get("real_name")
            except Exception:
                pass
            await kb.set_member(
                user_id, space, person, None if role == "none" else role, name
            )
        except KBError as e:
            failed.append(f"<@{person}>: {error_text(e)}")
    if failed:
        await ack(response_action="errors", errors={"users": " ".join(failed)[:300]})
        return
    await ack()
    await refresh_home(client, user_id)
