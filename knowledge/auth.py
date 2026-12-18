# Who is calling, and what they may do.
#
# Every request is made by a client (a bot, a tool, the dashboard) with its own
# `kb_` API key; only a SHA-256 of the key is stored.
#
# A client acts either as itself or for a person:
#
# - As itself, its grants decide: read (public entries), read_internal, write,
#   ingest, per space.
# - For a person, it sends `KB-Acting-As: <provider>:<id>` (e.g. slack:U0123),
#   and that person's role decides, whichever client they came through. A client
#   may only act for providers an operator allowed it (`act_as_providers`), so a
#   Discord bot can't claim to be a Slack user.
#
# People's roles:
# - helper in a space: read it (internal entries too), propose changes, and
#   approve or reject proposals
# - admin in a space: everything in it, including managing members
# - global admin (kb_person.is_admin): admin of every space, and manages people
#
# A space the caller has no access to is a 404, so the API doesn't reveal which
# spaces exist.
import re
import secrets
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest

from starlette.exceptions import HTTPException
from starlette.requests import Request

from knowledge.store import Actor
from knowledge.store import now
from knowledge.tables import Client
from knowledge.tables import Grant
from knowledge.tables import Identity
from knowledge.tables import Person
from knowledge.tables import Space

KEY_PREFIX = "kb_"
ACTING_AS_HEADER = "kb-acting-as"
_IDENTITY = re.compile(r"^([a-z][a-z0-9_-]{0,31}):(\S{1,200})$")

HELPER_PERMISSIONS = frozenset({"read", "read_internal", "propose", "review"})
ADMIN_PERMISSIONS = frozenset(
    {"read", "read_internal", "propose", "write", "ingest", "review", "manage"}
)


def new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> bytes:
    return sha256(key.encode("utf-8")).digest()


def key_hint(key: str) -> str:
    return f"{key[:7]}…{key[-4:]}"


class ApiError(HTTPException):
    def __init__(self, status: int, error: str, detail: str | None = None):
        super().__init__(status_code=status, detail=detail)
        self.error = error


def parse_identity(raw: str) -> tuple[str, str]:
    match = _IDENTITY.match(raw.strip())
    if not match:
        raise ApiError(
            400,
            "invalid_identity",
            "Identities look like provider:id, e.g. slack:U0123",
        )
    return match.group(1), match.group(2)


@dataclass(frozen=True)
class PersonInfo:
    id: int
    name: str | None
    is_admin: bool
    identity: str


@dataclass(frozen=True)
class Caller:
    client_id: int
    client_name: str
    act_as_providers: frozenset[str]
    person: PersonInfo | None = None

    @property
    def actor(self) -> Actor:
        return Actor(self.client_id, self.person.id if self.person else None)

    @property
    def is_global_admin(self) -> bool:
        return bool(self.person and self.person.is_admin)


@dataclass(frozen=True)
class SpaceAccess:
    id: int
    slug: str
    parent_id: int | None
    permissions: frozenset[str]
    role: str | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions


async def find_person(provider: str, external_id: str) -> dict | None:
    rows = await Person.raw(
        "SELECT p.id, p.name, p.is_admin FROM kb_identity i "
        "JOIN kb_person p ON p.id = i.person_id "
        "WHERE i.provider = {} AND i.external_id = {}",
        provider,
        external_id,
    )
    return rows[0] if rows else None


async def ensure_person(provider: str, external_id: str, name: str | None) -> int:
    """The person with this identity, created if they're new."""
    person = await find_person(provider, external_id)
    if person:
        if name and person["name"] != name:
            await Person.update({Person.name: name}).where(Person.id == person["id"])
        return person["id"]
    rows = await Person.insert(Person(name=name))
    person_id = rows[0]["id"]
    await Identity.insert(
        Identity(person_id=person_id, provider=provider, external_id=external_id)
    )
    return person_id


async def authenticate(req: Request) -> Caller:
    header = req.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError(401, "missing_api_key", "Send Authorization: Bearer <key>")
    digest = hash_key(token.strip())
    client = await Client.select().where(Client.key_hash == digest).first()
    if (
        client is None
        or client["disabled"]
        or not compare_digest(bytes(client["key_hash"]), digest)
    ):
        raise ApiError(401, "invalid_api_key")
    await Client.update({Client.last_used_at: now()}).where(Client.id == client["id"])
    caller = Caller(
        client_id=client["id"],
        client_name=client["name"],
        act_as_providers=frozenset(client["act_as_providers"] or ()),
    )

    acting_as = req.headers.get(ACTING_AS_HEADER)
    if not acting_as:
        return caller
    provider, external_id = parse_identity(acting_as)
    if provider not in caller.act_as_providers:
        raise ApiError(
            403, "cannot_act_as", f"This client may not act for {provider} users"
        )
    person = await find_person(provider, external_id)
    if person is None:
        raise ApiError(
            403,
            "unknown_person",
            f"{provider}:{external_id} has no access to the knowledge base",
        )
    return Caller(
        client_id=caller.client_id,
        client_name=caller.client_name,
        act_as_providers=caller.act_as_providers,
        person=PersonInfo(
            person["id"], person["name"], person["is_admin"], acting_as.strip()
        ),
    )


async def spaces(caller: Caller) -> dict[int, SpaceAccess]:
    """Every space the caller can see, with what it may do there."""
    if caller.is_global_admin:
        rows = await Space.select(Space.id, Space.slug, Space.parent_id)
        return {
            r["id"]: SpaceAccess(
                r["id"], r["slug"], r["parent_id"], ADMIN_PERMISSIONS, "admin"
            )
            for r in rows
        }
    if caller.person:
        rows = await Space.raw(
            "SELECT s.id, s.slug, s.parent_id, m.role FROM kb_membership m "
            "JOIN kb_space s ON s.id = m.space_id WHERE m.person_id = {}",
            caller.person.id,
        )
        return {
            r["id"]: SpaceAccess(
                r["id"],
                r["slug"],
                r["parent_id"],
                ADMIN_PERMISSIONS if r["role"] == "admin" else HELPER_PERMISSIONS,
                r["role"],
            )
            for r in rows
        }
    rows = await Grant.raw(
        "SELECT s.id, s.slug, s.parent_id, g.scopes FROM kb_grant g "
        "JOIN kb_space s ON s.id = g.space_id WHERE g.client_id = {}",
        caller.client_id,
    )
    return {
        r["id"]: SpaceAccess(r["id"], r["slug"], r["parent_id"], frozenset(r["scopes"]))
        for r in rows
    }


async def require(caller: Caller, slug: str, permission: str) -> SpaceAccess:
    """The space, if the caller may do `permission` in it: 404 if it can't see
    the space at all, 403 if it can but not that."""
    for access in (await spaces(caller)).values():
        if access.slug == slug:
            if not access.can(permission):
                raise ApiError(403, "forbidden", f"Needs the {permission} permission")
            return access
    raise ApiError(404, "space_not_found")


def require_person(caller: Caller) -> PersonInfo:
    if caller.person is None:
        raise ApiError(
            400,
            "person_required",
            "Send KB-Acting-As: <provider>:<id> for the person doing this",
        )
    return caller.person


def require_global_admin(caller: Caller) -> PersonInfo:
    person = require_person(caller)
    if not person.is_admin:
        raise ApiError(403, "forbidden", "Only knowledge base admins can do this")
    return person


@dataclass(frozen=True)
class Searchable:
    """Spaces to search, and which of them may show internal entries."""

    space_ids: list[int]
    internal_ids: list[int]


async def searchable(
    caller: Caller, space: SpaceAccess, include_parents: bool
) -> Searchable:
    """The space plus, if asked, every ancestor the caller can read."""
    allowed = await spaces(caller)
    chosen = [space]
    parent = space.parent_id
    seen = {space.id}
    while include_parents and parent is not None and parent not in seen:
        seen.add(parent)
        if parent in allowed and allowed[parent].can("read"):
            chosen.append(allowed[parent])
        row = await Space.select(Space.parent_id).where(Space.id == parent).first()
        parent = row["parent_id"] if row else None
    return Searchable(
        space_ids=[s.id for s in chosen],
        internal_ids=[s.id for s in chosen if s.can("read_internal")],
    )
