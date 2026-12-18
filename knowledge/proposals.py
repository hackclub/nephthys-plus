# Helpers propose changes; helpers and admins approve or reject them.
#
# A proposal is one of: create an entry, update an entry, archive an entry.
# Approving applies it (the reviewer may adjust the text first) in the same
# transaction that marks it approved, so it can't be applied twice.
from typing import Any

import asyncpg

from knowledge import events
from knowledge import store
from knowledge.auth import ApiError
from knowledge.store import Actor
from knowledge.store import now
from knowledge.tables import DB
from knowledge.tables import Entry
from knowledge.tables import Proposal

_SELECT = (
    "SELECT p.*, s.slug AS space, "
    "pp.name AS proposer_name, "
    "(SELECT array_agg(i.provider || ':' || i.external_id) FROM kb_identity i "
    " WHERE i.person_id = p.proposed_by) AS proposer_identities, "
    "rp.name AS reviewer_name, "
    "(SELECT array_agg(i.provider || ':' || i.external_id) FROM kb_identity i "
    " WHERE i.person_id = p.reviewed_by) AS reviewer_identities, "
    "e.question AS current_question, e.answer AS current_answer, "
    "e.url AS current_url, e.visibility AS current_visibility, "
    "c.name AS via_name "
    "FROM kb_proposal p JOIN kb_space s ON s.id = p.space_id "
    "LEFT JOIN kb_client c ON c.id = p.proposed_via "
    "LEFT JOIN kb_person pp ON pp.id = p.proposed_by "
    "LEFT JOIN kb_person rp ON rp.id = p.reviewed_by "
    "LEFT JOIN kb_entry e ON e.id = p.entry_id "
)


def _person(pid: int | None, name: str | None, identities: list | None) -> dict | None:
    if pid is None:
        return None
    return {"id": pid, "name": name, "identities": identities or []}


def proposal_json(row: dict[str, Any]) -> dict[str, Any]:
    current = None
    if row["entry_id"] is not None and row.get("current_question") is not None:
        current = {
            "question": row["current_question"],
            "answer": row["current_answer"],
            "url": row["current_url"],
            "visibility": row["current_visibility"],
        }
    return {
        "id": row["id"],
        "space": row["space"],
        "kind": row["kind"],
        "entry_id": row["entry_id"],
        "question": row["question"],
        "answer": row["answer"],
        "url": row["url"],
        "visibility": row["visibility"],
        "note": row["note"],
        "origin": row["origin"],
        "reference": row["reference"],
        "status": row["status"],
        "current": current,
        "proposed_by": _person(
            row["proposed_by"], row["proposer_name"], row["proposer_identities"]
        ),
        # The bot it came through; a proposal with no proposed_by was made by
        # that bot itself
        "proposed_via": row["via_name"],
        "reviewed_by": _person(
            row["reviewed_by"], row["reviewer_name"], row["reviewer_identities"]
        ),
        "review_note": row["review_note"],
        "result_entry_id": row["result_entry_id"],
        "created_at": row["created_at"].isoformat(),
        "reviewed_at": row["reviewed_at"].isoformat() if row["reviewed_at"] else None,
    }


async def get(space_id: int, proposal_id: int) -> dict[str, Any]:
    rows = await Proposal.raw(
        _SELECT + "WHERE p.space_id = {} AND p.id = {}", space_id, proposal_id
    )
    if not rows:
        raise ApiError(404, "proposal_not_found")
    return rows[0]


async def list_(
    space_id: int, status: str, proposed_by: int | None, limit: int, after: int
) -> list[dict[str, Any]]:
    if proposed_by is None:
        return await Proposal.raw(
            _SELECT + "WHERE p.space_id = {} AND p.status = {} AND p.id > {} "
            "ORDER BY p.id LIMIT {}",
            space_id,
            status,
            after,
            limit,
        )
    return await Proposal.raw(
        _SELECT + "WHERE p.space_id = {} AND p.status = {} AND p.id > {} "
        "AND p.proposed_by = {} ORDER BY p.id LIMIT {}",
        space_id,
        status,
        after,
        proposed_by,
        limit,
    )


async def editable_entry(space_id: int, entry_id: int) -> dict[str, Any]:
    """An entry that a proposal (or an admin) may change directly."""
    entry = await (
        Entry.select()
        .where((Entry.id == entry_id) & (Entry.space_id == space_id))
        .first()
    )
    if entry is None:
        raise ApiError(404, "entry_not_found")
    if entry["origin"] == "doc":
        raise ApiError(
            409,
            "managed_by_source",
            "This entry comes from a source document; change the source instead",
        )
    if entry["status"] == "archived":
        raise ApiError(409, "entry_archived")
    return entry


async def _emit(type_: str, space_id: int, proposal_id: int, actor: Actor) -> None:
    row = await get(space_id, proposal_id)
    await events.emit(
        type_, space_id, {"proposal": proposal_json(row)}, actor, public=False
    )


async def by_reference(space_id: int, client_id: int, reference: str) -> int | None:
    row = await (
        Proposal.select(Proposal.id)
        .where(
            (Proposal.space_id == space_id)
            & (Proposal.proposed_via == client_id)
            & (Proposal.reference == reference)
        )
        .first()
    )
    return row["id"] if row else None


def _already_proposed(proposal_id: int | None) -> ApiError:
    return ApiError(
        409,
        "already_proposed",
        f"Proposal {proposal_id} already came from this reference"
        if proposal_id
        else "A proposal already came from this reference",
    )


async def pending_questions(space_id: int, limit: int = 200) -> list[tuple[int, str]]:
    """Questions of pending create proposals, newest first, for duplicate checks."""
    rows = await (
        Proposal.select(Proposal.id, Proposal.question)
        .where(
            (Proposal.space_id == space_id)
            & (Proposal.status == "pending")
            & (Proposal.kind == "create")
        )
        .order_by(Proposal.id, ascending=False)
        .limit(limit)
    )
    return [(r["id"], r["question"]) for r in rows if r["question"]]


async def create(actor: Actor, space_id: int, fields: dict[str, Any]) -> int:
    reference = fields.get("reference")
    if reference and actor.client_id is not None:
        existing = await by_reference(space_id, actor.client_id, reference)
        if existing:
            raise _already_proposed(existing)
    try:
        rows = await Proposal.insert(
            Proposal(
                space_id=space_id,
                proposed_by=actor.person_id,
                proposed_via=actor.client_id,
                **fields,
            )
        )
    except asyncpg.UniqueViolationError:
        # Two at once with the same reference
        raise _already_proposed(None)
    proposal_id = rows[0]["id"]
    await store.audit(
        actor,
        "proposal.create",
        space_id=space_id,
        entry_id=fields.get("entry_id"),
        proposal_id=proposal_id,
    )
    await _emit("proposal.created", space_id, proposal_id, actor)
    return proposal_id


async def _close(
    actor: Actor,
    proposal: dict[str, Any],
    status: str,
    note: str | None,
    result_entry_id: int | None = None,
) -> None:
    """Moves a pending proposal to its final status, or 409 if someone else
    already did."""
    closed = await Proposal.raw(
        "UPDATE kb_proposal SET status = {}, reviewed_by = {}, review_note = {}, "
        "reviewed_at = {}, result_entry_id = {} "
        "WHERE id = {} AND status = 'pending' RETURNING id",
        status,
        actor.person_id if status != "withdrawn" else None,
        note,
        now(),
        result_entry_id,
        proposal["id"],
    )
    if not closed:
        raise ApiError(409, "proposal_closed", "This proposal was already handled")


async def approve(
    actor: Actor,
    proposal: dict[str, Any],
    overrides: dict[str, Any],
    note: str | None,
) -> int | None:
    """Applies the proposal, with any fields the reviewer changed, and returns
    the entry it created or changed."""
    if proposal["status"] != "pending":
        raise ApiError(409, "proposal_closed", "This proposal was already handled")
    space_id = proposal["space_id"]
    fields = {
        name: overrides.get(name, proposal[name])
        for name in ("question", "answer", "url", "visibility")
    }
    async with DB.transaction():
        await _close(actor, proposal, "approved", note)
        if proposal["kind"] == "create":
            entry_id = await store.create_entry(
                actor,
                space_id,
                fields["question"],
                fields["answer"],
                fields["url"],
                None,
                fields["visibility"] or "public",
                proposal_id=proposal["id"],
                origin="conversation"
                if proposal["origin"] == "conversation"
                else "manual",
            )
        else:
            entry = await editable_entry(space_id, proposal["entry_id"])
            entry_id = entry["id"]
            if proposal["kind"] == "archive":
                await store.archive_entry(actor, entry, proposal_id=proposal["id"])
            else:
                # Unset fields stay as they are, except a link the reviewer
                # cleared on purpose
                changes = {
                    name: value
                    for name, value in fields.items()
                    if (value is not None or (name == "url" and name in overrides))
                    and value != entry[name]
                }
                if changes:
                    await store.update_entry(
                        actor, entry, changes, proposal_id=proposal["id"]
                    )
        await Proposal.update({Proposal.result_entry_id: entry_id}).where(
            Proposal.id == proposal["id"]
        )
        await store.audit(
            actor,
            "proposal.approve",
            space_id=space_id,
            entry_id=entry_id,
            proposal_id=proposal["id"],
        )
        await _emit("proposal.approved", space_id, proposal["id"], actor)
        return entry_id


async def reject(actor: Actor, proposal: dict[str, Any], note: str | None) -> None:
    async with DB.transaction():
        await _close(actor, proposal, "rejected", note)
        await store.audit(
            actor,
            "proposal.reject",
            space_id=proposal["space_id"],
            proposal_id=proposal["id"],
        )
        await _emit("proposal.rejected", proposal["space_id"], proposal["id"], actor)


async def withdraw(actor: Actor, proposal: dict[str, Any]) -> None:
    async with DB.transaction():
        await _close(actor, proposal, "withdrawn", None)
        await store.audit(
            actor,
            "proposal.withdraw",
            space_id=proposal["space_id"],
            proposal_id=proposal["id"],
        )
        await _emit("proposal.withdrawn", proposal["space_id"], proposal["id"], actor)
