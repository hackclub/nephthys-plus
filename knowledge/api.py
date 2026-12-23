# The knowledge base HTTP API. See docs/knowledge.md for the full reference.
import asyncio
import contextlib
import logging
import secrets
from datetime import datetime
from typing import Annotated
from typing import Any
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel
from pydantic import Field
from pydantic import StringConstraints
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from knowledge import config
from knowledge import embed
from knowledge import events
from knowledge import proposals
from knowledge import search as search_mod
from knowledge import store
from knowledge.auth import ApiError
from knowledge.auth import authenticate
from knowledge.auth import Caller
from knowledge.auth import ensure_person
from knowledge.auth import find_person
from knowledge.auth import parse_identity
from knowledge.auth import require
from knowledge.auth import require_global_admin
from knowledge.auth import require_person
from knowledge.auth import searchable
from knowledge.auth import SpaceAccess
from knowledge.auth import spaces
from knowledge.parse import parse_markdown
from knowledge.parse import QA
from knowledge.parse import slugify
from knowledge.parse import unique_anchors
from knowledge.tables import DB
from knowledge.tables import Entry
from knowledge.tables import Membership
from knowledge.tables import Person
from knowledge.tables import Source
from knowledge.tables import Space
from knowledge.tables import Webhook

Question = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=config.MAX_QUESTION_CHARS
    ),
]
Answer = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=config.MAX_ANSWER_CHARS
    ),
]
# Only web links: entries' links are shown as clickable links by bots and
# the dashboard, so javascript: and the like must never get in
Url = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, max_length=2000, pattern=r"^https?://[^\s<>]+$"
    ),
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Visibility = Literal["public", "internal"]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$", max_length=63)]


class EntryIn(BaseModel):
    question: Question
    answer: Answer
    url: Url | None = None
    visibility: Visibility = "public"
    valid_until: datetime | None = None


class EntryPatch(BaseModel):
    question: Question | None = None
    answer: Answer | None = None
    url: Url | None = None
    visibility: Visibility | None = None
    valid_until: datetime | None = None


class SourceQA(BaseModel):
    question: Question
    answer: Answer
    anchor: str | None = Field(default=None, max_length=200)
    url: Url | None = None


class SourceIn(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    url: Url | None = None
    format: Literal["markdown", "qa"]
    content: str | None = Field(default=None, max_length=config.MAX_BODY_BYTES)
    entries: list[SourceQA] | None = Field(
        default=None, max_length=config.MAX_SOURCE_ENTRIES
    )


class FeedbackIn(BaseModel):
    helpful: bool


class ProposalIn(BaseModel):
    kind: Literal["create", "update", "archive"]
    entry_id: int | None = None
    question: Question | None = None
    answer: Answer | None = None
    url: Url | None = None
    visibility: Visibility | None = None
    note: Note | None = None
    origin: Literal["manual", "conversation"] = "manual"
    # Where a bot found it (a thread link, a ticket id). One proposal per
    # reference per bot, so re-sending is safe
    reference: str | None = Field(default=None, min_length=1, max_length=500)


class ApproveIn(BaseModel):
    question: Question | None = None
    answer: Answer | None = None
    url: Url | None = None
    visibility: Visibility | None = None
    note: Note | None = None


class RejectIn(BaseModel):
    note: Note | None = None


class MemberIn(BaseModel):
    role: Literal["helper", "admin"]
    name: str | None = Field(default=None, max_length=200)


class PersonIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    is_admin: bool | None = None


class SpaceIn(BaseModel):
    slug: Slug
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    parent: Slug | None = None


class SpacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class LinkIn(BaseModel):
    identity: str = Field(max_length=240)


class WebhookIn(BaseModel):
    url: Url
    events: list[str] = Field(min_length=1)
    spaces: list[Slug] = Field(min_length=1)


# --- helpers ----------------------------------------------------------------


def ok(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status)


async def body(req: Request, model: type[BaseModel]) -> Any:
    raw = await req.body()
    if len(raw) > config.MAX_BODY_BYTES:
        raise ApiError(413, "body_too_large")
    try:
        return model.model_validate_json(raw or b"{}")
    except ValidationError as e:
        raise ApiError(
            422, "invalid_body", e.json(include_url=False, include_context=False)
        )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def entry_json(row: dict[str, Any], space: str | None = None) -> dict[str, Any]:
    return {
        "id": row["id"],
        "space": space or row.get("space"),
        "question": row["question"],
        "answer": row["answer"],
        "url": row.get("url"),
        "origin": row.get("origin"),
        "status": row.get("status", "approved"),
        "visibility": row.get("visibility", "public"),
        "source": row.get("source"),
        "helpful": row.get("helpful", 0),
        "unhelpful": row.get("unhelpful", 0),
        "valid_until": _iso(row.get("valid_until")),
        "updated_at": _iso(row.get("updated_at")),
    }


async def _entry(space: SpaceAccess, entry_id: int) -> dict[str, Any]:
    row = await (
        Entry.select()
        .where((Entry.id == entry_id) & (Entry.space_id == space.id))
        .first()
    )
    if row is None or (
        row["visibility"] == "internal" and not space.can("read_internal")
    ):
        raise ApiError(404, "entry_not_found")
    return row


def _check_visibility(space: SpaceAccess, row: dict[str, Any] | None, new: str | None):
    """A client or person that can't read internal entries can't write them
    either: not touch an existing one, nor make one."""
    if space.can("read_internal"):
        return
    if row is not None and row["visibility"] == "internal":
        raise ApiError(404, "entry_not_found")
    if new == "internal":
        raise ApiError(403, "forbidden", "Writing internal entries needs read_internal")


def _int(value: str | None, name: str, default: int, low: int, high: int) -> int:
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        raise ApiError(400, "invalid_parameter", f"{name} must be an integer")
    return max(low, min(high, number))


def _page(req: Request, default: int = 50) -> tuple[int, int]:
    limit = _int(req.query_params.get("limit"), "limit", default, 1, 200)
    after = _int(req.query_params.get("after"), "after", 0, 0, 2**31 - 1)
    return limit, after


async def _refuse_pending_duplicate(req: Request, space: SpaceAccess, question: str):
    if req.query_params.get("allow_duplicate") == "true":
        return
    match = await search_mod.nearest_question(
        question, await proposals.pending_questions(space.id)
    )
    if match and match[1] >= config.DUPLICATE_SIMILARITY:
        raise ApiError(
            409,
            "duplicate_proposal",
            f"Pending proposal {match[0]} asks nearly the same ({match[1]:.2f})",
        )


async def _refuse_duplicate(
    req: Request, space: SpaceAccess, question: str, answer: str
):
    if req.query_params.get("allow_duplicate") == "true":
        return
    match = await search_mod.nearest(
        space.id, question, answer, include_internal=space.can("read_internal")
    )
    if match and match[1] >= config.DUPLICATE_SIMILARITY:
        raise ApiError(
            409,
            "duplicate",
            f"Entry {match[0]} is {match[1]:.2f} similar. Update it, or "
            "send ?allow_duplicate=true",
        )


# --- who am I ---------------------------------------------------------------


async def health(req: Request):
    try:
        await Entry.raw("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    return ok(
        {
            "healthy": db_ok,
            "database": db_ok,
            "embeddings": embed.model_name() is not None,
        }
    )


async def me(req: Request):
    """The caller as the API sees them: the client, the person it acts for,
    and what they can do in each space. Handy for building menus."""
    caller = await authenticate(req)
    access = await spaces(caller)
    person = caller.person
    return ok(
        {
            "client": caller.client_name,
            "person": None
            if person is None
            else {
                "id": person.id,
                "name": person.name,
                "identity": person.identity,
                "is_admin": person.is_admin,
            },
            "spaces": [
                {"slug": a.slug, "role": a.role, "permissions": sorted(a.permissions)}
                for a in sorted(access.values(), key=lambda a: a.slug)
            ],
        }
    )


# --- spaces -----------------------------------------------------------------


async def list_spaces(req: Request):
    caller = await authenticate(req)
    access = await spaces(caller)
    rows = await Space.raw(
        "SELECT s.id, s.slug, s.name, s.description, p.slug AS parent, "
        "(SELECT count(*) FROM kb_entry e WHERE e.space_id = s.id "
        " AND e.status = 'approved') AS entries, "
        "(SELECT count(*) FROM kb_proposal pr WHERE pr.space_id = s.id "
        " AND pr.status = 'pending') AS pending_proposals "
        "FROM kb_space s LEFT JOIN kb_space p ON p.id = s.parent_id "
        "WHERE s.id = ANY({}) ORDER BY s.slug",
        list(access),
    )
    return ok(
        {
            "spaces": [
                {
                    "slug": r["slug"],
                    "name": r["name"],
                    "description": r["description"],
                    "parent": r["parent"],
                    "role": access[r["id"]].role,
                    "permissions": sorted(access[r["id"]].permissions),
                    "entries": r["entries"],
                    "pending_proposals": r["pending_proposals"]
                    if access[r["id"]].can("review")
                    else None,
                }
                for r in rows
            ]
        }
    )


async def create_space(req: Request):
    caller = await authenticate(req)
    require_global_admin(caller)
    data: SpaceIn = await body(req, SpaceIn)
    parent_id = None
    if data.parent:
        parent = await Space.select(Space.id).where(Space.slug == data.parent).first()
        if parent is None:
            raise ApiError(404, "space_not_found", f"No parent space {data.parent!r}")
        parent_id = parent["id"]
    if await Space.exists().where(Space.slug == data.slug):
        raise ApiError(409, "space_exists")
    rows = await Space.insert(
        Space(
            slug=data.slug,
            name=data.name,
            description=data.description,
            parent_id=parent_id,
        )
    )
    await store.audit(caller.actor, "space.create", space_id=rows[0]["id"])
    return ok({"slug": data.slug, "name": data.name, "parent": data.parent}, 201)


async def patch_space(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "manage")
    data: SpacePatch = await body(req, SpacePatch)
    changes = data.model_dump(exclude_unset=True)
    if changes.get("name", "") is None:
        raise ApiError(422, "invalid_body", "name can't be null")
    if changes:
        await Space.update({getattr(Space, k): v for k, v in changes.items()}).where(
            Space.id == space.id
        )
        await store.audit(
            caller.actor, "space.update", space_id=space.id, detail=changes
        )
    return ok({"slug": space.slug, **changes})


# --- search and entries -----------------------------------------------------


async def search_space(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "read")
    query = (req.query_params.get("q") or "").strip()
    if not query:
        raise ApiError(400, "missing_query", "Pass the question as ?q=")
    if len(query) > config.MAX_QUESTION_CHARS * 4:
        raise ApiError(400, "query_too_long")
    k = _int(req.query_params.get("k"), "k", 5, 1, 25)
    include_parents = req.query_params.get("include_parents", "true") != "false"
    scope = await searchable(caller, space, include_parents)
    hits = await search_mod.search(scope.space_ids, scope.internal_ids, query, k)
    return ok(
        {
            "query": query,
            "semantic": embed.model_name() is not None,
            "results": [
                {
                    **entry_json(hit.entry),
                    "score": round(hit.score, 6),
                    "similarity": None
                    if hit.similarity is None
                    else round(hit.similarity, 4),
                    "matched_by": hit.matched_by,
                }
                for hit in hits
            ],
        }
    )


async def list_entries(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "read")
    status = req.query_params.get("status", "approved")
    if status not in ("draft", "approved", "archived"):
        raise ApiError(
            400, "invalid_parameter", "status is draft, approved or archived"
        )
    limit, after = _page(req)
    rows = await Entry.raw(
        "SELECT e.id, e.question, e.answer, e.url, e.origin, e.status, "
        "e.visibility, e.helpful, e.unhelpful, e.valid_until, e.updated_at, "
        "src.external_ref AS source FROM kb_entry e "
        "LEFT JOIN kb_source src ON src.id = e.source_id "
        "WHERE e.space_id = {} AND e.status = {} AND e.id > {} "
        "AND (e.visibility = 'public' OR {}) "
        "ORDER BY e.id LIMIT {}",
        space.id,
        status,
        after,
        space.can("read_internal"),
        limit + 1,
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return ok(
        {
            "entries": [entry_json(r, space.slug) for r in rows],
            "next": rows[-1]["id"] if more else None,
        }
    )


async def get_entry(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "read")
    row = await _entry(space, req.path_params["id"])
    if row["source_id"] is not None:
        source = (
            await Source.select(Source.external_ref)
            .where(Source.id == row["source_id"])
            .first()
        )
        row["source"] = source["external_ref"] if source else None
    return ok(entry_json(row, space.slug))


async def create_entry(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "write")
    data: EntryIn = await body(req, EntryIn)
    _check_visibility(space, None, data.visibility)
    await _refuse_duplicate(req, space, data.question, data.answer)
    entry_id = await store.create_entry(
        caller.actor,
        space.id,
        data.question,
        data.answer,
        data.url,
        data.valid_until,
        data.visibility,
    )
    return ok(entry_json(await _entry(space, entry_id), space.slug), 201)


async def _editor(caller: Caller, slug: str) -> SpaceAccess:
    try:
        return await require(caller, slug, "write")
    except ApiError:
        return await require(caller, slug, "review")


async def patch_entry(req: Request):
    caller = await authenticate(req)
    space = await _editor(caller, req.path_params["space"])
    row = await proposals.editable_entry(space.id, req.path_params["id"])
    data: EntryPatch = await body(req, EntryPatch)
    changes = data.model_dump(exclude_unset=True)
    _check_visibility(space, row, changes.get("visibility"))
    for required in ("question", "answer", "visibility"):
        if required in changes and changes[required] is None:
            raise ApiError(422, "invalid_body", f"{required} can't be null")
    if changes:
        await store.update_entry(caller.actor, row, changes)
    return ok(entry_json(await _entry(space, row["id"]), space.slug))


async def delete_entry(req: Request):
    caller = await authenticate(req)
    space = await _editor(caller, req.path_params["space"])
    row = await proposals.editable_entry(space.id, req.path_params["id"])
    _check_visibility(space, row, None)
    await store.archive_entry(caller.actor, row)
    return ok({"id": row["id"], "status": "archived"})


async def entry_feedback(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "read")
    row = await _entry(space, req.path_params["id"])
    data: FeedbackIn = await body(req, FeedbackIn)
    await store.record_feedback(row["id"], data.helpful)
    return ok({"id": row["id"], "recorded": True})


# --- proposals --------------------------------------------------------------


async def create_proposal(req: Request):
    """People propose through a bot (KB-Acting-As, needs the propose
    permission). A bot may also propose on its own, say an answer it found in
    a resolved support thread: that needs ingest, and only creates or updates entries."""
    caller = await authenticate(req)
    if caller.person is None:
        space = await require(caller, req.path_params["space"], "ingest")
    else:
        space = await require(caller, req.path_params["space"], "propose")
    data: ProposalIn = await body(req, ProposalIn)
    if caller.person is None and data.kind == "archive":
        raise ApiError(
            400,
            "person_required",
            "Only people can propose removing entries",
        )
    _check_visibility(space, None, data.visibility)
    if data.kind == "create":
        if not data.question or not data.answer:
            raise ApiError(
                422, "invalid_body", "A new entry needs a question and answer"
            )
        if data.entry_id is not None:
            raise ApiError(
                422, "invalid_body", "entry_id is only for update and archive"
            )
        if data.reference:
            existing = await proposals.by_reference(
                space.id, caller.client_id, data.reference
            )
            if existing:
                raise ApiError(
                    409,
                    "already_proposed",
                    f"Proposal {existing} came from this reference",
                )
        await _refuse_duplicate(req, space, data.question, data.answer)
        await _refuse_pending_duplicate(req, space, data.question)
    else:
        if data.entry_id is None:
            raise ApiError(422, "invalid_body", f"{data.kind} needs entry_id")
        await proposals.editable_entry(space.id, data.entry_id)
        if data.kind == "update" and not any(
            v is not None
            for v in (data.question, data.answer, data.url, data.visibility)
        ):
            raise ApiError(422, "invalid_body", "Nothing to change")
    proposal_id = await proposals.create(caller.actor, space.id, data.model_dump())
    row = await proposals.get(space.id, proposal_id)
    return ok(proposals.proposal_json(row), 201)


async def list_proposals(req: Request):
    caller = await authenticate(req)
    person = require_person(caller)
    space = await require(caller, req.path_params["space"], "propose")
    status = req.query_params.get("status", "pending")
    if status not in ("pending", "approved", "rejected", "withdrawn"):
        raise ApiError(400, "invalid_parameter", "Unknown status")
    # Reviewers see everyone's; helpers see their own
    mine = req.query_params.get("mine") == "true" or not space.can("review")
    limit, after = _page(req)
    rows = await proposals.list_(
        space.id, status, person.id if mine else None, limit + 1, after
    )
    more = len(rows) > limit
    rows = rows[:limit]
    return ok(
        {
            "proposals": [proposals.proposal_json(r) for r in rows],
            "next": rows[-1]["id"] if more else None,
        }
    )


async def _visible_proposal(caller: Caller, space: SpaceAccess, proposal_id: int):
    row = await proposals.get(space.id, proposal_id)
    person = require_person(caller)
    if not space.can("review") and row["proposed_by"] != person.id:
        raise ApiError(404, "proposal_not_found")
    return row


async def get_proposal(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "propose")
    row = await _visible_proposal(caller, space, req.path_params["id"])
    return ok(proposals.proposal_json(row))


async def approve_proposal(req: Request):
    caller = await authenticate(req)
    require_person(caller)
    space = await require(caller, req.path_params["space"], "review")
    row = await proposals.get(space.id, req.path_params["id"])
    data: ApproveIn = await body(req, ApproveIn)
    overrides = data.model_dump(exclude_unset=True, exclude={"note"})
    # A null link means no link; everything else needs a value
    for name, value in overrides.items():
        if value is None and name != "url":
            raise ApiError(422, "invalid_body", f"{name} can't be null")
    await proposals.approve(caller.actor, row, overrides, data.note)
    return ok(proposals.proposal_json(await proposals.get(space.id, row["id"])))


async def reject_proposal(req: Request):
    caller = await authenticate(req)
    require_person(caller)
    space = await require(caller, req.path_params["space"], "review")
    row = await proposals.get(space.id, req.path_params["id"])
    data: RejectIn = await body(req, RejectIn)
    await proposals.reject(caller.actor, row, data.note)
    return ok(proposals.proposal_json(await proposals.get(space.id, row["id"])))


async def withdraw_proposal(req: Request):
    caller = await authenticate(req)
    person = require_person(caller)
    space = await require(caller, req.path_params["space"], "propose")
    row = await _visible_proposal(caller, space, req.path_params["id"])
    if row["proposed_by"] != person.id:
        raise ApiError(
            403, "forbidden", "Only the person who proposed it can withdraw it"
        )
    await proposals.withdraw(caller.actor, row)
    return ok(proposals.proposal_json(await proposals.get(space.id, row["id"])))


# --- members and people -----------------------------------------------------


async def list_members(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "manage")
    rows = await Membership.raw(
        "SELECT p.id, p.name, p.is_admin, m.role, "
        "(SELECT array_agg(i.provider || ':' || i.external_id) FROM kb_identity i "
        " WHERE i.person_id = p.id) AS identities "
        "FROM kb_membership m JOIN kb_person p ON p.id = m.person_id "
        "WHERE m.space_id = {} ORDER BY m.role, p.name",
        space.id,
    )
    return ok(
        {
            "members": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "role": r["role"],
                    "identities": r["identities"] or [],
                }
                for r in rows
            ]
        }
    )


async def put_member(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "manage")
    provider, external_id = parse_identity(req.path_params["identity"])
    data: MemberIn = await body(req, MemberIn)
    person_id = await ensure_person(provider, external_id, data.name)
    await Membership.raw(
        "INSERT INTO kb_membership (person_id, space_id, role) VALUES ({}, {}, {}) "
        "ON CONFLICT (person_id, space_id) DO UPDATE SET role = EXCLUDED.role",
        person_id,
        space.id,
        data.role,
    )
    await store.audit(
        caller.actor,
        "member.set",
        space_id=space.id,
        detail={"identity": f"{provider}:{external_id}", "role": data.role},
    )
    return ok({"identity": f"{provider}:{external_id}", "role": data.role})


async def delete_member(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "manage")
    provider, external_id = parse_identity(req.path_params["identity"])
    person = await find_person(provider, external_id)
    if person:
        await Membership.delete().where(
            (Membership.person_id == person["id"]) & (Membership.space_id == space.id)
        )
        await store.audit(
            caller.actor,
            "member.remove",
            space_id=space.id,
            detail={"identity": f"{provider}:{external_id}"},
        )
    return ok({"identity": f"{provider}:{external_id}", "role": None})


async def _helper_client(req: Request):
    """A bot keeping its own helpers in a space, as itself."""
    caller = await authenticate(req)
    if caller.person is not None:
        raise ApiError(403, "forbidden", "Only a bot, as itself, can do this")
    space = await require(caller, req.path_params["space"], "ingest")
    provider, external_id = parse_identity(req.path_params["identity"])
    if provider not in caller.act_as_providers:
        raise ApiError(
            403, "cannot_act_as", f"This client may not act for {provider} users"
        )
    return caller, space, provider, external_id


async def put_helper(req: Request):
    caller, space, provider, external_id = await _helper_client(req)
    data: PersonIn = await body(req, PersonIn)
    person = await find_person(provider, external_id)
    person_id = (
        person["id"]
        if person
        else await ensure_person(provider, external_id, data.name)
    )
    added = await Membership.raw(
        "INSERT INTO kb_membership (person_id, space_id, role) VALUES ({}, {}, 'helper') "
        "ON CONFLICT (person_id, space_id) DO NOTHING RETURNING person_id",
        person_id,
        space.id,
    )
    if added:
        await store.audit(
            caller.actor,
            "member.set",
            space_id=space.id,
            detail={"identity": f"{provider}:{external_id}", "role": "helper"},
        )
    return ok({"identity": f"{provider}:{external_id}", "added": bool(added)})


async def delete_helper(req: Request):
    caller, space, provider, external_id = await _helper_client(req)
    person = await find_person(provider, external_id)
    if person:
        await Membership.delete().where(
            (Membership.person_id == person["id"])
            & (Membership.space_id == space.id)
            & (Membership.role == "helper")
        )
        await store.audit(
            caller.actor,
            "member.remove",
            space_id=space.id,
            detail={"identity": f"{provider}:{external_id}"},
        )
    return ok({"identity": f"{provider}:{external_id}"})


async def list_people(req: Request):
    caller = await authenticate(req)
    require_global_admin(caller)
    rows = await Person.raw(
        "SELECT p.id, p.name, p.is_admin, "
        "(SELECT array_agg(i.provider || ':' || i.external_id) FROM kb_identity i "
        " WHERE i.person_id = p.id) AS identities, "
        "(SELECT coalesce(json_agg(json_build_object('space', s.slug, 'role', m.role)), '[]') "
        " FROM kb_membership m JOIN kb_space s ON s.id = m.space_id "
        " WHERE m.person_id = p.id) AS spaces "
        "FROM kb_person p ORDER BY p.name"
    )
    return ok(
        {
            "people": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "is_admin": r["is_admin"],
                    "identities": r["identities"] or [],
                    "spaces": r["spaces"] if isinstance(r["spaces"], list) else [],
                }
                for r in rows
            ]
        }
    )


async def put_person(req: Request):
    caller = await authenticate(req)
    admin = require_global_admin(caller)
    provider, external_id = parse_identity(req.path_params["identity"])
    data: PersonIn = await body(req, PersonIn)
    person_id = await ensure_person(provider, external_id, data.name)
    if data.is_admin is not None:
        if person_id == admin.id and not data.is_admin:
            raise ApiError(409, "cannot_demote_self", "Ask another admin to do this")
        await Person.update({Person.is_admin: data.is_admin}).where(
            Person.id == person_id
        )
    await store.audit(
        caller.actor,
        "person.set",
        detail={"identity": f"{provider}:{external_id}", **data.model_dump()},
    )
    return ok({"id": person_id, "identity": f"{provider}:{external_id}"})


async def link_identity(req: Request):
    """Gives a person another identity (e.g. their Discord account), so they
    keep the same roles whichever bot they use."""
    caller = await authenticate(req)
    require_global_admin(caller)
    provider, external_id = parse_identity(req.path_params["identity"])
    person = await find_person(provider, external_id)
    if person is None:
        raise ApiError(404, "person_not_found")
    data: LinkIn = await body(req, LinkIn)
    other = parse_identity(data.identity)
    existing = await find_person(*other)
    if existing and existing["id"] != person["id"]:
        raise ApiError(409, "identity_taken", "That identity belongs to someone else")
    if not existing:
        await Person.raw(
            "INSERT INTO kb_identity (person_id, provider, external_id) VALUES ({}, {}, {})",
            person["id"],
            other[0],
            other[1],
        )
        await store.audit(
            caller.actor,
            "person.link",
            detail={"identity": f"{provider}:{external_id}", "linked": ":".join(other)},
        )
    return ok({"id": person["id"], "linked": ":".join(other)})


# --- sources ----------------------------------------------------------------


def _source_qas(data: SourceIn) -> list[QA]:
    if data.format == "markdown":
        if data.content is None:
            raise ApiError(422, "invalid_body", "format markdown needs content")
        qas = parse_markdown(data.content)
        if len(qas) > config.MAX_SOURCE_ENTRIES:
            raise ApiError(413, "too_many_entries")
        too_long = [
            qa.question[:80]
            for qa in qas
            if len(qa.question) > config.MAX_QUESTION_CHARS
            or len(qa.answer) > config.MAX_ANSWER_CHARS
        ]
        if too_long:
            raise ApiError(422, "entry_too_long", f"Too long: {too_long[0]!r}")
        return qas
    if data.entries is None:
        raise ApiError(422, "invalid_body", "format qa needs entries")
    anchors = unique_anchors([e.anchor or slugify(e.question) for e in data.entries])
    return [
        QA(e.question, e.answer, anchor, e.url)
        for e, anchor in zip(data.entries, anchors)
    ]


def _preview(diff: store.SourceDiff) -> dict[str, list[str]]:
    return {
        "created": [qa.question for qa in diff.created],
        "updated": [qa.question for qa in diff.updated],
        "archived": [row["question"] for row in diff.archived],
    }


async def put_source(req: Request):
    """Create or replace a source. With ?dry_run=true, says what would change
    (the questions themselves) without changing anything."""
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "ingest")
    ref = req.path_params["ref"]
    if not ref or len(ref) > 500:
        raise ApiError(400, "invalid_source_ref")
    data: SourceIn = await body(req, SourceIn)
    qas = _source_qas(data)
    if req.query_params.get("dry_run") == "true":
        unchanged, diff = await store.plan_source(
            space.id, ref, data.title, data.url, qas
        )
        return ok(
            {
                "source": ref,
                "entries": len(qas),
                "dry_run": True,
                "unchanged": unchanged,
                "created": len(diff.created),
                "updated": len(diff.updated),
                "archived": len(diff.archived),
                "preview": _preview(diff),
            }
        )
    result = await store.sync_source(
        caller.actor,
        space.id,
        ref,
        data.title,
        data.url,
        qas,
        content=data.content if data.format == "markdown" else None,
    )
    return ok(
        {
            "source": ref,
            "entries": len(qas),
            "unchanged": result.unchanged,
            "created": result.created,
            "updated": result.updated,
            "archived": result.archived,
        }
    )


_SOURCE_COLUMNS = (
    "src.id, src.external_ref, src.title, src.url, src.created_at, src.updated_at, "
    "src.content IS NOT NULL AS editable, c.name AS kept_by, "
    "count(e.id) FILTER (WHERE e.status = 'approved') AS entries "
)
_SOURCE_FROM = (
    "FROM kb_source src LEFT JOIN kb_entry e ON e.source_id = src.id "
    "LEFT JOIN kb_client c ON c.id = src.created_by "
)


def _source_json(row: dict) -> dict:
    return {
        "ref": row["external_ref"],
        "title": row["title"],
        "url": row["url"],
        "entries": row["entries"],
        "editable": row["editable"],
        "kept_by": row["kept_by"],
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
    }


async def list_sources(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "read")
    rows = await Entry.raw(
        "SELECT " + _SOURCE_COLUMNS + _SOURCE_FROM + "WHERE src.space_id = {} "
        "GROUP BY src.id, c.name ORDER BY src.external_ref",
        space.id,
    )
    return ok({"sources": [_source_json(r) for r in rows]})


async def get_source(req: Request):
    """One source, with its text (when it was sent as markdown) and the live
    entries it made that the caller may see."""
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "read")
    rows = await Entry.raw(
        "SELECT "
        + _SOURCE_COLUMNS
        + ", src.content "
        + _SOURCE_FROM
        + "WHERE src.space_id = {} AND src.external_ref = {} GROUP BY src.id, c.name",
        space.id,
        req.path_params["ref"],
    )
    if not rows:
        raise ApiError(404, "source_not_found")
    source = rows[0]
    entries = await Entry.raw(
        "SELECT e.id, e.question, e.visibility FROM kb_entry e "
        "WHERE e.source_id = {} AND e.status = 'approved' "
        "AND (e.visibility = 'public' OR {}) ORDER BY e.id",
        source["id"],
        space.can("read_internal"),
    )
    return ok(
        {
            **_source_json(source),
            "content": source["content"],
            "entries": [
                {
                    "id": e["id"],
                    "question": e["question"],
                    "visibility": e["visibility"],
                }
                for e in entries
            ],
        }
    )


async def delete_source(req: Request):
    caller = await authenticate(req)
    space = await require(caller, req.path_params["space"], "ingest")
    source = await (
        Source.select()
        .where(
            (Source.space_id == space.id)
            & (Source.external_ref == req.path_params["ref"])
        )
        .first()
    )
    if source is None:
        raise ApiError(404, "source_not_found")
    archived = await store.delete_source(caller.actor, source)
    return ok({"source": source["external_ref"], "archived": archived})


# --- webhooks ---------------------------------------------------------------


def _check_webhook_url(url: str) -> None:
    parsed = urlparse(url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme == "https" and parsed.hostname:
        return
    if parsed.scheme == "http" and local and config.ENVIRONMENT != "production":
        return
    raise ApiError(422, "invalid_webhook_url", "Webhook URLs must be https")


def _client_only(caller: Caller) -> Caller:
    """Webhooks belong to the client, so its own grants decide, not a person's."""
    return Caller(caller.client_id, caller.client_name, caller.act_as_providers)


async def create_webhook(req: Request):
    caller = _client_only(await authenticate(req))
    data: WebhookIn = await body(req, WebhookIn)
    _check_webhook_url(data.url)
    unknown = sorted(set(data.events) - set(events.EVENT_TYPES))
    if unknown:
        raise ApiError(
            422, "invalid_events", f"Unknown {unknown}; use {list(events.EVENT_TYPES)}"
        )
    granted = {a.slug: a.id for a in (await spaces(caller)).values()}
    missing = [s for s in data.spaces if s not in granted]
    if missing:
        raise ApiError(404, "space_not_found", f"No access to {missing}")
    secret = "whsec_" + secrets.token_urlsafe(32)
    rows = await Webhook.insert(
        Webhook(
            client_id=caller.client_id,
            url=data.url,
            secret=secret,
            events=sorted(set(data.events)),
            space_ids=sorted({granted[s] for s in data.spaces}),
        )
    )
    await store.audit(
        caller.actor, "webhook.create", detail={"url": data.url, "events": data.events}
    )
    return ok(
        {
            "id": rows[0]["id"],
            "url": data.url,
            "events": sorted(set(data.events)),
            "spaces": sorted(set(data.spaces)),
            "secret": secret,
        },
        201,
    )


async def list_webhooks(req: Request):
    caller = _client_only(await authenticate(req))
    rows = await Webhook.raw(
        "SELECT w.id, w.url, w.events, w.active, w.created_at, "
        "(SELECT array_agg(s.slug ORDER BY s.slug) FROM kb_space s "
        " WHERE s.id = ANY(w.space_ids)) AS spaces, "
        "(SELECT count(*) FROM kb_delivery d WHERE d.webhook_id = w.id "
        " AND d.status = 'failed') AS failed, "
        "(SELECT count(*) FROM kb_delivery d WHERE d.webhook_id = w.id "
        " AND d.status = 'pending') AS pending "
        "FROM kb_webhook w WHERE w.client_id = {} ORDER BY w.id",
        caller.client_id,
    )
    return ok(
        {
            "webhooks": [
                {
                    "id": r["id"],
                    "url": r["url"],
                    "events": r["events"],
                    "spaces": r["spaces"] or [],
                    "active": r["active"],
                    "pending": r["pending"],
                    "failed": r["failed"],
                    "created_at": _iso(r["created_at"]),
                }
                for r in rows
            ]
        }
    )


async def delete_webhook(req: Request):
    caller = _client_only(await authenticate(req))
    deleted = await Webhook.raw(
        "DELETE FROM kb_webhook WHERE id = {} AND client_id = {} RETURNING id",
        req.path_params["id"],
        caller.client_id,
    )
    if not deleted:
        raise ApiError(404, "webhook_not_found")
    await store.audit(caller.actor, "webhook.delete", detail={"id": deleted[0]["id"]})
    return ok({"id": deleted[0]["id"], "deleted": True})


# --- app --------------------------------------------------------------------


async def on_error(req: Request, exc: Exception):
    if isinstance(exc, ApiError):
        payload = {"error": exc.error}
        if exc.detail:
            payload["detail"] = exc.detail
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
        return JSONResponse(payload, status_code=exc.status_code, headers=headers)
    if isinstance(exc, HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
    logging.exception("Unhandled error", exc_info=exc)
    return JSONResponse({"error": "internal_error"}, status_code=500)


async def _keep_embedded():
    while True:
        try:
            if done := await store.reembed_stale():
                logging.info(f"Embedded {done} entries")
        except Exception:
            logging.exception("Couldn't embed older entries")
        await asyncio.sleep(3600)


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    config.require_database_url()
    await DB.start_connection_pool()
    embedding = asyncio.create_task(_keep_embedded())
    stop = asyncio.Event()
    deliveries = asyncio.create_task(events.run_deliveries(stop))
    try:
        yield
    finally:
        stop.set()
        embedding.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await embedding
        await deliveries
        await DB.close_connection_pool()


SPACE = "/v1/spaces/{space}"
routes = [
    Route("/health", health, methods=["GET"]),
    Route("/v1/me", me, methods=["GET"]),
    Route("/v1/spaces", list_spaces, methods=["GET"]),
    Route("/v1/spaces", create_space, methods=["POST"]),
    Route(SPACE, patch_space, methods=["PATCH"]),
    Route(f"{SPACE}/search", search_space, methods=["GET"]),
    Route(f"{SPACE}/entries", list_entries, methods=["GET"]),
    Route(f"{SPACE}/entries", create_entry, methods=["POST"]),
    Route(f"{SPACE}/entries/{{id:int}}", get_entry, methods=["GET"]),
    Route(f"{SPACE}/entries/{{id:int}}", patch_entry, methods=["PATCH"]),
    Route(f"{SPACE}/entries/{{id:int}}", delete_entry, methods=["DELETE"]),
    Route(f"{SPACE}/entries/{{id:int}}/feedback", entry_feedback, methods=["POST"]),
    Route(f"{SPACE}/proposals", list_proposals, methods=["GET"]),
    Route(f"{SPACE}/proposals", create_proposal, methods=["POST"]),
    Route(f"{SPACE}/proposals/{{id:int}}", get_proposal, methods=["GET"]),
    Route(f"{SPACE}/proposals/{{id:int}}/approve", approve_proposal, methods=["POST"]),
    Route(f"{SPACE}/proposals/{{id:int}}/reject", reject_proposal, methods=["POST"]),
    Route(
        f"{SPACE}/proposals/{{id:int}}/withdraw", withdraw_proposal, methods=["POST"]
    ),
    Route(f"{SPACE}/members", list_members, methods=["GET"]),
    Route(f"{SPACE}/members/{{identity}}", put_member, methods=["PUT"]),
    Route(f"{SPACE}/members/{{identity}}", delete_member, methods=["DELETE"]),
    Route(f"{SPACE}/helpers/{{identity}}", put_helper, methods=["PUT"]),
    Route(f"{SPACE}/helpers/{{identity}}", delete_helper, methods=["DELETE"]),
    Route(f"{SPACE}/sources", list_sources, methods=["GET"]),
    Route(f"{SPACE}/sources/{{ref:path}}", get_source, methods=["GET"]),
    Route(f"{SPACE}/sources/{{ref:path}}", put_source, methods=["PUT"]),
    Route(f"{SPACE}/sources/{{ref:path}}", delete_source, methods=["DELETE"]),
    Route("/v1/people", list_people, methods=["GET"]),
    Route("/v1/people/{identity}", put_person, methods=["PUT"]),
    Route("/v1/people/{identity}/identities", link_identity, methods=["POST"]),
    Route("/v1/webhooks", list_webhooks, methods=["GET"]),
    Route("/v1/webhooks", create_webhook, methods=["POST"]),
    Route("/v1/webhooks/{id:int}", delete_webhook, methods=["DELETE"]),
]

app = Starlette(
    routes=routes,
    lifespan=lifespan,
    exception_handlers={Exception: on_error, HTTPException: on_error},
    debug=False,
)
