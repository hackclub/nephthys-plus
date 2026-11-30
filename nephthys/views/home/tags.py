from nephthys.database.tables import User
from nephthys.views.home.category_tags import get_category_tags_view
from nephthys.views.home.team_tags import get_team_tags_view

HEADER_BLOCKS = 3


async def get_tags_view(user: User | None) -> dict:
    team = await get_team_tags_view(user)
    category = await get_category_tags_view(user)
    return {
        "type": "home",
        "blocks": [
            *team["blocks"],
            {"type": "divider"},
            *category["blocks"][HEADER_BLOCKS:],
        ],
    }
