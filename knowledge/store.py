"""Writes to the knowledge base. Every write is recorded in kb_audit, and the
ones other bots may care about are emitted as events for webhooks."""

from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from typing import Any

from knowledge import embed
from knowledge import events
from knowledge.parse import QA
from knowledge.parse import content_hash
from knowledge.tables import Audit
from knowledge.tables import Entry
from knowledge.tables import Source


def now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Actor:
    """Who made a change: always a client, and the person it acted for, if any."""

    client_id: int | None
    person_id: int | None = None


SYSTEM = Actor(None, None)


async def audit(
    actor: Actor,
    action: str,
    *,
    space_id: int | None = None,
    entry_id: int | None = None,
    source_id: int | None = None,
    proposal_id: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    await Audit.insert(
        Audit(
            client_id=actor.client_id,
            person_id=actor.person_id,
            action=action,
            space_id=space_id,
            entry_id=entry_id,
            source_id=source_id,
            proposal_id=proposal_id,
            detail=detail,
        )
    )


async def _entry_event(type_: str, entry_id: int, actor: Actor) -> None:
    rows = await Entry.raw(
        "SELECT e.id, e.space_id, s.slug AS space, e.question, e.answer, e.url, "
        "e.status, e.origin, e.visibility FROM kb_entry e "
        "JOIN kb_space s ON s.id = e.space_id WHERE e.id = {}",
        entry_id,
    )
    if rows:
        row = rows[0]
        await events.emit(
            type_,
            row["space_id"],
            {"entry": {k: v for k, v in row.items() if k != "space_id"}},
            actor,
            public=row["visibility"] == "public",
        )


async def _embedding_fields(question: str, answer: str) -> dict[Any, Any]:
    vectors = await embed.embed_entries([(question, answer)])
    if vectors is None:
        return {Entry.embedding: None, Entry.embed_model: None}
    return {Entry.embedding: vectors[0], Entry.embed_model: embed.model_name()}


async def create_entry(
    actor: Actor,
    space_id: int,
    question: str,
    answer: str,
    url: str | None,
    valid_until: datetime | None,
    visibility: str = "public",
    proposal_id: int | None = None,
    origin: str = "manual",
) -> int:
    fields = await _embedding_fields(question, answer)
    entry = Entry(
        space_id=space_id,
        question=question,
        answer=answer,
        url=url,
        status="approved",
        origin=origin,
        valid_until=valid_until,
        visibility=visibility,
        created_by=actor.client_id,
        embedding=fields[Entry.embedding],
        embed_model=fields[Entry.embed_model],
    )
    rows = await Entry.insert(entry)
    entry_id = rows[0]["id"]
    await audit(
        actor,
        "entry.create",
        space_id=space_id,
        entry_id=entry_id,
        proposal_id=proposal_id,
    )
    await _entry_event("entry.created", entry_id, actor)
    return entry_id


async def update_entry(
    actor: Actor,
    entry: dict[str, Any],
    changes: dict[str, Any],
    proposal_id: int | None = None,
) -> None:
    values: dict[Any, Any] = {Entry.updated_at: now()}
    for name, value in changes.items():
        values[getattr(Entry, name)] = value
    if "question" in changes or "answer" in changes:
        values.update(
            await _embedding_fields(
                changes.get("question", entry["question"]),
                changes.get("answer", entry["answer"]),
            )
        )
    await Entry.update(values).where(Entry.id == entry["id"])
    await audit(
        actor,
        "entry.update",
        space_id=entry["space_id"],
        entry_id=entry["id"],
        proposal_id=proposal_id,
        detail={"fields": sorted(changes)},
    )
    await _entry_event("entry.updated", entry["id"], actor)


async def archive_entry(
    actor: Actor, entry: dict[str, Any], proposal_id: int | None = None
) -> None:
    await Entry.update({Entry.status: "archived", Entry.updated_at: now()}).where(
        Entry.id == entry["id"]
    )
    await audit(
        actor,
        "entry.archive",
        space_id=entry["space_id"],
        entry_id=entry["id"],
        proposal_id=proposal_id,
    )
    await _entry_event("entry.archived", entry["id"], actor)


async def record_feedback(entry_id: int, helpful: bool) -> None:
    column = Entry.helpful if helpful else Entry.unhelpful
    await Entry.update({column: column + 1}).where(Entry.id == entry_id)


@dataclass
class SyncResult:
    source_id: int
    unchanged: bool
    created: int = 0
    updated: int = 0
    archived: int = 0


async def sync_source(
    actor: Actor,
    space_id: int,
    external_ref: str,
    title: str | None,
    url: str | None,
    qas: list[QA],
) -> SyncResult:
    """Makes the source's approved entries match `qas`, matched up by anchor.
    New anchors are created, changed ones updated (and re-embedded), missing
    ones archived. Sending the same content again changes nothing."""
    digest = content_hash(qas, title, url)
    source = (
        await Source.select()
        .where((Source.space_id == space_id) & (Source.external_ref == external_ref))
        .first()
    )
    if source and source["content_hash"] == digest:
        return SyncResult(source_id=source["id"], unchanged=True)

    if source:
        source_id = source["id"]
        await Source.update(
            {
                Source.title: title,
                Source.url: url,
                Source.content_hash: digest,
                Source.updated_at: now(),
            }
        ).where(Source.id == source_id)
        existing = {
            row["anchor"]: row
            for row in await Entry.select(
                Entry.id,
                Entry.anchor,
                Entry.question,
                Entry.answer,
                Entry.url,
                Entry.status,
            ).where(Entry.source_id == source_id)
        }
    else:
        rows = await Source.insert(
            Source(
                space_id=space_id,
                external_ref=external_ref,
                kind="doc",
                title=title,
                url=url,
                content_hash=digest,
                created_by=actor.client_id,
            )
        )
        source_id = rows[0]["id"]
        existing = {}

    result = SyncResult(source_id=source_id, unchanged=False)
    to_embed = [
        qa
        for qa in qas
        if qa.anchor not in existing
        or (existing[qa.anchor]["question"], existing[qa.anchor]["answer"])
        != (qa.question, qa.answer)
    ]
    vectors = await embed.embed_entries([(qa.question, qa.answer) for qa in to_embed])
    vector_for = {
        qa.anchor: (vectors[i] if vectors else None) for i, qa in enumerate(to_embed)
    }
    model = embed.model_name() if vectors else None

    for qa in qas:
        old = existing.get(qa.anchor)
        if old is None:
            await Entry.insert(
                Entry(
                    space_id=space_id,
                    source_id=source_id,
                    anchor=qa.anchor,
                    question=qa.question,
                    answer=qa.answer,
                    url=qa.url,
                    status="approved",
                    origin="doc",
                    created_by=actor.client_id,
                    embedding=vector_for.get(qa.anchor),
                    embed_model=model,
                )
            )
            result.created += 1
            continue
        changes: dict[Any, Any] = {}
        if qa.anchor in vector_for:
            changes.update(
                {
                    Entry.question: qa.question,
                    Entry.answer: qa.answer,
                    Entry.embedding: vector_for[qa.anchor],
                    Entry.embed_model: model,
                }
            )
        if old["url"] != qa.url:
            changes[Entry.url] = qa.url
        if old["status"] != "approved":
            changes[Entry.status] = "approved"
        if changes:
            changes[Entry.updated_at] = now()
            await Entry.update(changes).where(Entry.id == old["id"])
            result.updated += 1

    gone = [
        row["id"]
        for anchor, row in existing.items()
        if anchor not in {qa.anchor for qa in qas} and row["status"] != "archived"
    ]
    if gone:
        await Entry.update({Entry.status: "archived", Entry.updated_at: now()}).where(
            Entry.id.is_in(gone)
        )
        result.archived = len(gone)

    await audit(
        actor,
        "source.sync",
        space_id=space_id,
        source_id=source_id,
        detail={
            "external_ref": external_ref,
            "created": result.created,
            "updated": result.updated,
            "archived": result.archived,
        },
    )
    await events.emit(
        "source.synced",
        space_id,
        {
            "source": external_ref,
            "created": result.created,
            "updated": result.updated,
            "archived": result.archived,
        },
        actor,
        public=True,
    )
    return result


async def delete_source(actor: Actor, source: dict[str, Any]) -> int:
    """Archives the source's entries and removes the source."""
    archived = await Entry.raw(
        "UPDATE kb_entry SET status = 'archived', updated_at = now() "
        "WHERE source_id = {} AND status <> 'archived' RETURNING id",
        source["id"],
    )
    await Source.delete().where(Source.id == source["id"])
    await audit(
        actor,
        "source.delete",
        space_id=source["space_id"],
        source_id=source["id"],
        detail={"external_ref": source["external_ref"], "archived": len(archived)},
    )
    return len(archived)
