from nephthys.database.raw_migration import raw_migration

ID = "2026-12-24T12:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Add send_as_me to API keys"


async def forwards():
    return raw_migration(
        migration_id=ID,
        app_name="nephthys",
        description=DESCRIPTION,
        forwards="""
ALTER TABLE "api_key" ADD COLUMN IF NOT EXISTS "send_as_me" BOOLEAN NOT NULL DEFAULT FALSE;
""",
        backwards="""
ALTER TABLE "api_key" DROP COLUMN IF EXISTS "send_as_me";
""",
    )
