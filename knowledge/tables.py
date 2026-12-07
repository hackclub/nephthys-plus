"""Tables for the knowledge base. The schema itself is created by the raw SQL
migrations in knowledge/migrations; these classes only describe it for queries.
Foreign keys are plain Integer columns here, the constraints live in SQL."""

from piccolo.columns import Array
from piccolo.columns import BigSerial
from piccolo.columns import Boolean
from piccolo.columns import Bytea
from piccolo.columns import Integer
from piccolo.columns import JSONB
from piccolo.columns import Real
from piccolo.columns import Serial
from piccolo.columns import Text
from piccolo.columns import Timestamptz
from piccolo.columns.defaults.timestamptz import TimestamptzNow
from piccolo.engine.postgres import PostgresEngine
from piccolo.table import Table

from knowledge import config

DB = PostgresEngine(config={"dsn": config.DATABASE_URL or ""})

# What a client's grant on a space can allow when it acts on its own behalf
SCOPES = ("read", "read_internal", "write", "ingest")
ROLES = ("helper", "admin")
VISIBILITIES = ("public", "internal")
STATUSES = ("draft", "approved", "archived")
ORIGINS = ("manual", "doc", "conversation")


class Space(Table, tablename="kb_space", db=DB):
    """A collection of entries, e.g. one program. Searches can also include a
    space's parents, so program spaces share a general one."""

    id = Serial(primary_key=True)
    slug = Text(unique=True)
    name = Text()
    description = Text(null=True, default=None)
    parent_id = Integer(null=True, default=None)
    created_at = Timestamptz(default=TimestamptzNow())


class Client(Table, tablename="kb_client", db=DB):
    """A bot or tool that uses the API. Only a hash of its key is stored."""

    id = Serial(primary_key=True)
    name = Text(unique=True)
    key_hash = Bytea(unique=True)
    key_hint = Text()
    disabled = Boolean(default=False)
    # Identity providers ("slack", "hca", ...) whose people this client may
    # act for, with the KB-Acting-As header. Empty: it only acts as itself.
    act_as_providers = Array(Text(), default=list)
    created_at = Timestamptz(default=TimestamptzNow())
    last_used_at = Timestamptz(null=True, default=None)


class Grant(Table, tablename="kb_grant", db=DB):
    """What a client may do in a space: any of read, write, ingest."""

    id = Serial(primary_key=True)
    client_id = Integer()
    space_id = Integer()
    scopes = Array(Text())


class Source(Table, tablename="kb_source", db=DB):
    """A document a client keeps in sync (an FAQ canvas, a docs page). Its
    entries are replaced whenever the client sends a new version."""

    id = Serial(primary_key=True)
    space_id = Integer()
    external_ref = Text()
    kind = Text(default="doc")
    title = Text(null=True, default=None)
    url = Text(null=True, default=None)
    content_hash = Text()
    # The document as sent, when it was markdown, so people can edit it later
    content = Text(null=True, default=None)
    created_by = Integer(null=True, default=None)
    created_at = Timestamptz(default=TimestamptzNow())
    updated_at = Timestamptz(default=TimestamptzNow())


class Entry(Table, tablename="kb_entry", db=DB):
    id = Serial(primary_key=True)
    space_id = Integer()
    source_id = Integer(null=True, default=None)
    anchor = Text(null=True, default=None)
    question = Text()
    answer = Text()
    url = Text(null=True, default=None)
    status = Text(default="approved")
    origin = Text(default="manual")
    # internal: only shown to people with a role in the space (and clients
    # with read_internal), never to bots answering askers
    visibility = Text(default="public")
    embedding = Array(Real(), null=True, default=None)
    embed_model = Text(null=True, default=None)
    evidence_count = Integer(default=1)
    helpful = Integer(default=0)
    unhelpful = Integer(default=0)
    valid_until = Timestamptz(null=True, default=None)
    created_by = Integer(null=True, default=None)
    created_at = Timestamptz(default=TimestamptzNow())
    updated_at = Timestamptz(default=TimestamptzNow())


class Audit(Table, tablename="kb_audit", db=DB):
    """Every write, with the client that made it, so one bot's changes can be
    found and rolled back."""

    id = BigSerial(primary_key=True)
    client_id = Integer(null=True, default=None)
    person_id = Integer(null=True, default=None)
    proposal_id = Integer(null=True, default=None)
    action = Text()
    space_id = Integer(null=True, default=None)
    entry_id = Integer(null=True, default=None)
    source_id = Integer(null=True, default=None)
    detail = JSONB(null=True, default=None)
    created_at = Timestamptz(default=TimestamptzNow())


class Person(Table, tablename="kb_person", db=DB):
    """Someone who uses the knowledge base through any bot or the dashboard.
    is_admin makes them an admin of every space."""

    id = Serial(primary_key=True)
    name = Text(null=True, default=None)
    is_admin = Boolean(default=False)
    created_at = Timestamptz(default=TimestamptzNow())


class Identity(Table, tablename="kb_identity", db=DB):
    """How a person is known on one platform, e.g. slack:U0123 or hca:abc.
    One person can have several."""

    id = Serial(primary_key=True)
    person_id = Integer()
    provider = Text()
    external_id = Text()


class Membership(Table, tablename="kb_membership", db=DB):
    id = Serial(primary_key=True)
    person_id = Integer()
    space_id = Integer()
    role = Text()


class Proposal(Table, tablename="kb_proposal", db=DB):
    """A change a helper asked for, waiting for an admin."""

    id = Serial(primary_key=True)
    space_id = Integer()
    kind = Text()
    entry_id = Integer(null=True, default=None)
    question = Text(null=True, default=None)
    answer = Text(null=True, default=None)
    url = Text(null=True, default=None)
    visibility = Text(null=True, default=None)
    note = Text(null=True, default=None)
    # manual: a person asked for it. conversation: a bot drew it from an
    # answered question; reference says where (a thread link, a ticket id)
    origin = Text(default="manual")
    reference = Text(null=True, default=None)
    status = Text(default="pending")
    proposed_by = Integer(null=True, default=None)
    proposed_via = Integer(null=True, default=None)
    reviewed_by = Integer(null=True, default=None)
    review_note = Text(null=True, default=None)
    result_entry_id = Integer(null=True, default=None)
    created_at = Timestamptz(default=TimestamptzNow())
    reviewed_at = Timestamptz(null=True, default=None)


class Webhook(Table, tablename="kb_webhook", db=DB):
    id = Serial(primary_key=True)
    client_id = Integer()
    url = Text()
    secret = Text()
    events = Array(Text())
    space_ids = Array(Integer())
    active = Boolean(default=True)
    created_at = Timestamptz(default=TimestamptzNow())


class Event(Table, tablename="kb_event", db=DB):
    id = BigSerial(primary_key=True)
    type = Text()
    space_id = Integer(null=True, default=None)
    payload = JSONB()
    created_at = Timestamptz(default=TimestamptzNow())


class Delivery(Table, tablename="kb_delivery", db=DB):
    id = BigSerial(primary_key=True)
    webhook_id = Integer()
    event_id = Integer()
    status = Text(default="pending")
    attempts = Integer(default=0)
    next_attempt_at = Timestamptz(default=TimestamptzNow())
    last_error = Text(null=True, default=None)
    delivered_at = Timestamptz(null=True, default=None)
