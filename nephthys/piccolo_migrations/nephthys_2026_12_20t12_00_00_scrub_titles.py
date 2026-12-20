from piccolo.apps.migrations.auto.migration_manager import MigrationManager

from nephthys.database.tables import Ticket
from nephthys.utils.title import clean_title

ID = "2026-12-20T12:00:00:000000"
VERSION = "1.34.0"
DESCRIPTION = "Remove AI reasoning and emails from ticket titles"


async def forwards():
    manager = MigrationManager(
        migration_id=ID, app_name="nephthys", description=DESCRIPTION
    )

    async def run():
        rows = await Ticket.select(Ticket.id, Ticket.title).where(
            Ticket.title.is_not_null()
        )
        for row in rows:
            title = clean_title(row["title"])
            if title != row["title"]:
                await Ticket.update({Ticket.title: title}).where(Ticket.id == row["id"])

    manager.add_raw(run)
    return manager
