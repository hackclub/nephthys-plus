from blockkit import Actions
from blockkit import Button
from blockkit import Home

from nephthys.database.tables import User
from nephthys.views.home import AppHomeView
from nephthys.views.home.components.header import get_header_components


async def get_preferences_view(db_user: User | None):
    toggle = []
    if db_user and db_user.helper:
        actions = Actions()
        actions.add_element(
            Button(
                text="Show credit notes"
                if db_user.hide_jev_notes
                else "Hide credit notes",
                action_id="toggle-jev-notes",
            )
        )
        toggle = [actions]

    return Home(
        [
            *get_header_components(db_user, AppHomeView.PREFERENCES),
            *toggle,
        ]
    ).build()
