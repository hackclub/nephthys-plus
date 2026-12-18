from nephthys.database.raw_migration import raw_migration

ID = "2026-12-18T22:00:00:000000"
VERSION = "1.40.0"
DESCRIPTION = "Add ticket_note table for internal helper notes"


async def forwards():
    return raw_migration(
        migration_id=ID,
        app_name="nephthys",
        description=DESCRIPTION,
        forwards="""
CREATE TABLE ticket_note (
    id SERIAL PRIMARY KEY,
    "ticketId" INTEGER NOT NULL REFERENCES "Ticket"(id) ON DELETE CASCADE,
    "authorId" INTEGER NOT NULL REFERENCES "User"(id),
    text TEXT NOT NULL,
    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ticket_note_ticket_id_idx ON ticket_note ("ticketId");
""",
        backwards="""
DROP TABLE IF EXISTS ticket_note;
""",
    )
