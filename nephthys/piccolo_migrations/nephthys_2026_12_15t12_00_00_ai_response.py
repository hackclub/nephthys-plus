from nephthys.database.raw_migration import raw_migration

ID = "2026-12-15T12:00:00:000000"
VERSION = "1.39.0"
DESCRIPTION = "Preserve AI answers and helper rejection feedback"


async def forwards():
    return raw_migration(
        migration_id=ID,
        app_name="nephthys",
        description=DESCRIPTION,
        forwards="""
CREATE TABLE ai_response (
    id SERIAL PRIMARY KEY,
    channel_id TEXT NOT NULL,
    message_ts TEXT NOT NULL,
    thread_ts TEXT NOT NULL,
    program TEXT NOT NULL,
    question TEXT NOT NULL,
    response TEXT NOT NULL,
    model TEXT NOT NULL,
    rejected_by TEXT,
    reason TEXT,
    rejected_at TIMESTAMPTZ,
    removed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (channel_id, message_ts)
);
""",
        backwards="DROP TABLE IF EXISTS ai_response;",
    )
