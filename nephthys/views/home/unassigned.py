import pytz
from blockkit import Button
from blockkit import Divider
from blockkit import Header
from blockkit import Home
from blockkit import Section

from nephthys.database.enums import TicketStatus
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.utils.ticket_methods import get_question_message_link
from nephthys.views.home import AppHomeView
from nephthys.views.home.assigned import pagination_buttons
from nephthys.views.home.assigned import TICKETS_PER_PAGE
from nephthys.views.home.components.error_screen import error_screen
from nephthys.views.home.components.header import get_header_components

async def get_unassigned_tickets_view(user: User | None, page: int = 1):
    header = get_header_components(user, AppHomeView.UNASSIGNED)

    if not user or not user.helper:
        return error_screen(
            header,
            ":rac_info: you're not a helper!",
            "only helpers can see the unassigned queue.",
        )

    total = await Ticket.count().where(
        Ticket.assigned_to.is_null() & (Ticket.status != TicketStatus.CLOSED)
    )
    if total == 0:
        return error_screen(
            header,
            ":rac_cute: queue is empty",
            "every open ticket has a helper. nice!",
        )

    total_pages = (total + TICKETS_PER_PAGE - 1) // TICKETS_PER_PAGE
    page = max(1, min(page, total_pages))

    tickets = (
        await Ticket.objects(Ticket.opened_by)
        .where(Ticket.assigned_to.is_null() & (Ticket.status != TicketStatus.CLOSED))
        .order_by(Ticket.created_at, ascending=True)  # oldest waiting first
        .limit(TICKETS_PER_PAGE)
        .offset((page - 1) * TICKETS_PER_PAGE)
    )
    # ...build the Section + Divider rows exactly like assigned.py does...
    if total_pages > 1:
        ticket_blocks.append(
            pagination_buttons(page, total_pages, "unassigned-queue-page")
        )

    return Home(
        [*header, Header(f":rac_cute: {total} unassigned tickets"), *ticket_blocks]
    ).build()