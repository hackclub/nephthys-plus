from piccolo.apps.migrations.auto.migration_manager import MigrationManager

from knowledge.tables import Entry

ID = "2026-12-09T10:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Knowledge base: keep a markdown source's text so it can be edited"

# No braces anywhere in this SQL: Piccolo's raw() treats them as placeholders
FORWARDS = "ALTER TABLE kb_source ADD COLUMN content TEXT;"
BACKWARDS = "ALTER TABLE kb_source DROP COLUMN IF EXISTS content;"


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
