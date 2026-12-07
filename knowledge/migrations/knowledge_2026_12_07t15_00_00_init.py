from piccolo.apps.migrations.auto.migration_manager import MigrationManager

from knowledge.tables import Entry

ID = "2026-12-07T15:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Knowledge base: spaces, clients, grants, sources, entries, audit"

FORWARDS = """
CREATE TABLE kb_space (
    id SERIAL PRIMARY KEY,
    -- No braces anywhere in this SQL: Piccolo's raw() treats them as placeholders
    slug TEXT NOT NULL UNIQUE
        CHECK (slug ~ '^[a-z0-9][a-z0-9-]*$' AND length(slug) <= 63),
    name TEXT NOT NULL,
    description TEXT,
    parent_id INTEGER REFERENCES kb_space(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE kb_client (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    key_hash BYTEA NOT NULL UNIQUE,
    key_hint TEXT NOT NULL,
    disabled BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at TIMESTAMPTZ
);

CREATE TABLE kb_grant (
    id SERIAL PRIMARY KEY,
    client_id INTEGER NOT NULL REFERENCES kb_client(id) ON DELETE CASCADE,
    space_id INTEGER NOT NULL REFERENCES kb_space(id) ON DELETE CASCADE,
    scopes TEXT[] NOT NULL CHECK (scopes <@ ARRAY['read', 'write', 'ingest']),
    UNIQUE (client_id, space_id)
);

CREATE TABLE kb_source (
    id SERIAL PRIMARY KEY,
    space_id INTEGER NOT NULL REFERENCES kb_space(id) ON DELETE CASCADE,
    external_ref TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'doc',
    title TEXT,
    url TEXT,
    content_hash TEXT NOT NULL,
    created_by INTEGER REFERENCES kb_client(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (space_id, external_ref)
);

CREATE TABLE kb_entry (
    id SERIAL PRIMARY KEY,
    space_id INTEGER NOT NULL REFERENCES kb_space(id) ON DELETE CASCADE,
    source_id INTEGER REFERENCES kb_source(id) ON DELETE SET NULL,
    anchor TEXT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    url TEXT,
    status TEXT NOT NULL DEFAULT 'approved'
        CHECK (status IN ('draft', 'approved', 'archived')),
    origin TEXT NOT NULL DEFAULT 'manual'
        CHECK (origin IN ('manual', 'doc', 'conversation')),
    embedding REAL[],
    embed_model TEXT,
    evidence_count INTEGER NOT NULL DEFAULT 1,
    helpful INTEGER NOT NULL DEFAULT 0,
    unhelpful INTEGER NOT NULL DEFAULT 0,
    valid_until TIMESTAMPTZ,
    created_by INTEGER REFERENCES kb_client(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX kb_entry_space_status ON kb_entry (space_id, status);
CREATE UNIQUE INDEX kb_entry_source_anchor ON kb_entry (source_id, anchor)
    WHERE source_id IS NOT NULL;
CREATE INDEX kb_entry_fts ON kb_entry
    USING GIN (to_tsvector('english', question || ' ' || answer));

CREATE TABLE kb_audit (
    id BIGSERIAL PRIMARY KEY,
    client_id INTEGER REFERENCES kb_client(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    space_id INTEGER,
    entry_id INTEGER,
    source_id INTEGER,
    detail JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX kb_audit_client ON kb_audit (client_id, created_at);
"""

BACKWARDS = """
DROP TABLE IF EXISTS kb_audit;
DROP TABLE IF EXISTS kb_entry;
DROP TABLE IF EXISTS kb_source;
DROP TABLE IF EXISTS kb_grant;
DROP TABLE IF EXISTS kb_client;
DROP TABLE IF EXISTS kb_space;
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
