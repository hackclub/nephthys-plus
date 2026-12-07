from piccolo.apps.migrations.auto.migration_manager import MigrationManager

from knowledge.tables import Entry

ID = "2026-12-07T18:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Knowledge base: people, roles, proposals, webhooks, entry visibility"

# No braces anywhere in this SQL: Piccolo's raw() treats them as placeholders
FORWARDS = """
ALTER TABLE kb_entry ADD COLUMN visibility TEXT NOT NULL DEFAULT 'public'
    CHECK (visibility IN ('public', 'internal'));

ALTER TABLE kb_grant DROP CONSTRAINT kb_grant_scopes_check;
ALTER TABLE kb_grant ADD CONSTRAINT kb_grant_scopes_check
    CHECK (scopes <@ ARRAY['read', 'read_internal', 'write', 'ingest']);

ALTER TABLE kb_client ADD COLUMN act_as_providers TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[];

CREATE TABLE kb_person (
    id SERIAL PRIMARY KEY,
    name TEXT,
    is_admin BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb_identity (
    id SERIAL PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES kb_person(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    external_id TEXT NOT NULL,
    UNIQUE (provider, external_id)
);

CREATE TABLE kb_membership (
    id SERIAL PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES kb_person(id) ON DELETE CASCADE,
    space_id INTEGER NOT NULL REFERENCES kb_space(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('helper', 'admin')),
    UNIQUE (person_id, space_id)
);

CREATE TABLE kb_proposal (
    id SERIAL PRIMARY KEY,
    space_id INTEGER NOT NULL REFERENCES kb_space(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('create', 'update', 'archive')),
    entry_id INTEGER REFERENCES kb_entry(id) ON DELETE CASCADE,
    question TEXT,
    answer TEXT,
    url TEXT,
    visibility TEXT CHECK (visibility IN ('public', 'internal')),
    note TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'withdrawn')),
    proposed_by INTEGER REFERENCES kb_person(id) ON DELETE SET NULL,
    proposed_via INTEGER REFERENCES kb_client(id) ON DELETE SET NULL,
    reviewed_by INTEGER REFERENCES kb_person(id) ON DELETE SET NULL,
    review_note TEXT,
    result_entry_id INTEGER REFERENCES kb_entry(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at TIMESTAMPTZ
);
CREATE INDEX kb_proposal_space_status ON kb_proposal (space_id, status);

ALTER TABLE kb_audit ADD COLUMN person_id INTEGER REFERENCES kb_person(id) ON DELETE SET NULL;
ALTER TABLE kb_audit ADD COLUMN proposal_id INTEGER;

CREATE TABLE kb_webhook (
    id SERIAL PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES kb_client(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    secret TEXT NOT NULL,
    events TEXT[] NOT NULL,
    space_ids INTEGER[] NOT NULL,
    active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb_event (
    id BIGSERIAL PRIMARY KEY,
    type TEXT NOT NULL,
    space_id INTEGER,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb_delivery (
    id BIGSERIAL PRIMARY KEY,
    webhook_id INTEGER NOT NULL REFERENCES kb_webhook(id) ON DELETE CASCADE,
    event_id BIGINT NOT NULL REFERENCES kb_event(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'delivered', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_error TEXT,
    delivered_at TIMESTAMPTZ
);
CREATE INDEX kb_delivery_due ON kb_delivery (next_attempt_at) WHERE status = 'pending';
"""

BACKWARDS = """
DROP TABLE IF EXISTS kb_delivery;
DROP TABLE IF EXISTS kb_event;
DROP TABLE IF EXISTS kb_webhook;
ALTER TABLE kb_audit DROP COLUMN IF EXISTS proposal_id;
ALTER TABLE kb_audit DROP COLUMN IF EXISTS person_id;
DROP TABLE IF EXISTS kb_proposal;
DROP TABLE IF EXISTS kb_membership;
DROP TABLE IF EXISTS kb_identity;
DROP TABLE IF EXISTS kb_person;
ALTER TABLE kb_client DROP COLUMN IF EXISTS act_as_providers;
ALTER TABLE kb_grant DROP CONSTRAINT kb_grant_scopes_check;
ALTER TABLE kb_grant ADD CONSTRAINT kb_grant_scopes_check
    CHECK (scopes <@ ARRAY['read', 'write', 'ingest']);
ALTER TABLE kb_entry DROP COLUMN IF EXISTS visibility;
"""


def _block(sql: str) -> str:
    return f"DO $kb_migration$ BEGIN {sql} END $kb_migration$;"


async def forwards():
    manager = MigrationManager(
        migration_id=ID, app_name="knowledge", description=DESCRIPTION
    )

    async def run():
        await Entry.raw(_block(FORWARDS))

    async def run_backwards():
        await Entry.raw(_block(BACKWARDS))

    manager.add_raw(run)
    manager.add_raw_backwards(run_backwards)
    return manager
