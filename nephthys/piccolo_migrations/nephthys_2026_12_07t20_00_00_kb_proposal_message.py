from nephthys.database.raw_migration import raw_migration

ID = "2026-12-07T20:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Add kb_proposal_message table"


async def forwards():
    return raw_migration(
        migration_id=ID,
        app_name="nephthys",
        description=DESCRIPTION,
        forwards="""
CREATE TABLE kb_proposal_message (
    id SERIAL PRIMARY KEY,
    space TEXT NOT NULL,
    proposal_id INTEGER NOT NULL,
    channel_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    UNIQUE (space, proposal_id)
);
""",
        backwards="""
DROP TABLE IF EXISTS kb_proposal_message;
""",
    )
