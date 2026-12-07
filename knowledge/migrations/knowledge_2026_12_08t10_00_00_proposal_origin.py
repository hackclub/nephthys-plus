from piccolo.apps.migrations.auto.migration_manager import MigrationManager

from knowledge.tables import Entry

ID = "2026-12-08T10:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Knowledge base: where a proposal came from, and bot-made proposals"

# No braces anywhere in this SQL: Piccolo's raw() treats them as placeholders
FORWARDS = """
ALTER TABLE kb_proposal ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual'
    CHECK (origin IN ('manual', 'conversation'));
ALTER TABLE kb_proposal ADD COLUMN reference TEXT;
CREATE UNIQUE INDEX kb_proposal_reference
    ON kb_proposal (space_id, proposed_via, reference)
    WHERE reference IS NOT NULL;
"""

BACKWARDS = """
DROP INDEX IF EXISTS kb_proposal_reference;
ALTER TABLE kb_proposal DROP COLUMN IF EXISTS reference;
ALTER TABLE kb_proposal DROP COLUMN IF EXISTS origin;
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
