from nephthys.database.raw_migration import raw_migration

ID = "2026-11-29T12:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Add skipResolveConfirm to users"


async def forwards():
    return raw_migration(
        migration_id=ID,
        app_name="nephthys",
        description=DESCRIPTION,
        forwards="""
ALTER TABLE "User" ADD COLUMN IF NOT EXISTS "skipResolveConfirm" BOOLEAN NOT NULL DEFAULT FALSE;
""",
        backwards="""
ALTER TABLE "User" DROP COLUMN IF EXISTS "skipResolveConfirm";
""",
    )
