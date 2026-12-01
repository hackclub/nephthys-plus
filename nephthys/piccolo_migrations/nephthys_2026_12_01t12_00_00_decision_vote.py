from nephthys.database.raw_migration import raw_migration

ID = "2026-12-01T12:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Add decision_vote table"


async def forwards():
    return raw_migration(
        migration_id=ID,
        app_name="nephthys",
        description=DESCRIPTION,
        forwards="""
CREATE TABLE decision_vote (
    id SERIAL PRIMARY KEY,
    voter TEXT NOT NULL UNIQUE,
    backend TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
""",
        backwards="""
DROP TABLE IF EXISTS decision_vote;
""",
    )
