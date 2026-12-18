from nephthys.database.tables import User
from nephthys.views.home import AppHomeView
from nephthys.views.home.anchor import get_anchor_blocks
from nephthys.views.home.components.header import get_header


async def get_decision_view(user: User | None) -> dict:
    header = get_header(user, AppHomeView.DECISIONS)
    return {"type": "home", "blocks": [*header, *await get_anchor_blocks(user)]}
