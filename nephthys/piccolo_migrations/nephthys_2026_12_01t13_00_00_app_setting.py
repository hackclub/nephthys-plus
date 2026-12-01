from nephthys.database.raw_migration import raw_migration

ID = "2026-12-01T13:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Add app_setting table"


async def forwards():
    return raw_migration(
        migration_id=ID,
        app_name="nephthys",
        description=DESCRIPTION,
        forwards="""
CREATE TABLE app_setting (
    id SERIAL PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    value TEXT NOT NULL
);
""",
        backwards="""
DROP TABLE IF EXISTS app_setting;
""",
    )
