from datetime import datetime

from starlette.requests import Request
from starlette.responses import JSONResponse

from nephthys.api.auth import authenticate_request
from nephthys.api.ticket import ticket_to_json
from nephthys.database.enums import TicketStatus
from nephthys.database.tables import TagsOnTickets
from nephthys.database.tables import TeamTag
from nephthys.database.tables import Ticket

MAX_LIMIT = 1000

SORT_COLUMNS = {
    "created_at": Ticket.created_at,
    "last_msg_at": Ticket.last_msg_at,
    "closed_at": Ticket.closed_at,
    "assigned_at": Ticket.assigned_at,
}


async def tickets_list(req: Request):
    include_description = await authenticate_request(req)
    params = req.query_params

    filter_status = params.get("status")
    if filter_status:
        try:
            filter_status = TicketStatus(filter_status.upper())
        except ValueError:
            return JSONResponse(
                {"error": f"Invalid status parameter: {filter_status}"}, status_code=400
            )
    filter_created_after = params.get("since") or params.get("after")
    if filter_created_after:
        try:
            filter_created_after = datetime.fromisoformat(filter_created_after)
        except ValueError:
            msg = f"created_after parameter is not a valid ISO datetime: {filter_created_after}"
            return JSONResponse({"error": msg}, status_code=400)
    filter_created_before = params.get("until") or params.get("before")
    if filter_created_before:
        try:
            filter_created_before = datetime.fromisoformat(filter_created_before)
        except ValueError:
            msg = f"created_before parameter is not a valid ISO datetime: {filter_created_before}"
            return JSONResponse({"error": msg}, status_code=400)

    search = (params.get("q") or params.get("search") or "").strip()
    tags = [
        part.strip()
        for raw in params.getlist("tag")
        for part in raw.split(",")
        if part.strip()
    ]
    category = (params.get("category") or params.get("category_tag") or "").strip()
    assigned_to = (params.get("assigned_to") or params.get("assignee") or "").strip()
    opened_by = (params.get("opened_by") or params.get("user") or "").strip()

    sort = params.get("sort") or "created_at"
    if sort not in SORT_COLUMNS:
        return JSONResponse(
            {
                "error": f"Invalid sort parameter: {sort}",
                "allowed": sorted(SORT_COLUMNS),
            },
            status_code=400,
        )
    order = (params.get("order") or "asc").lower()
    if order not in ("asc", "desc"):
        return JSONResponse(
            {"error": f"Invalid order parameter: {order}", "allowed": ["asc", "desc"]},
            status_code=400,
        )

    limit = None
    if params.get("limit") is not None:
        try:
            limit = int(params["limit"])
        except ValueError:
            return JSONResponse({"error": "limit must be an integer"}, status_code=400)
        if limit < 1 or limit > MAX_LIMIT:
            return JSONResponse(
                {"error": f"limit must be between 1 and {MAX_LIMIT}"}, status_code=400
            )
    offset = 0
    if params.get("offset") is not None:
        try:
            offset = int(params["offset"])
        except ValueError:
            return JSONResponse({"error": "offset must be an integer"}, status_code=400)
        if offset < 0:
            return JSONResponse({"error": "offset must be >= 0"}, status_code=400)

    is_narrowed = bool(search or tags or category or assigned_to or opened_by)
    if (
        (not filter_status or filter_status == TicketStatus.CLOSED)
        and not filter_created_after
        and not filter_created_before
        and not is_narrowed
    ):
        # Prevent returning a massive number of tickets by default
        # If they want them, they should set a big date range explicitly
        # (that may also be disallowed in the future if it impacts performance too much)
        msg = "Provided filters are too broad"
        tip = (
            "Please provide a ?since= or ?until= parameter, ?status=open or "
            "?status=in_progress, or narrow with ?q=, ?tag=, ?category=, "
            "?assigned_to= or ?opened_by="
        )
        return JSONResponse({"error": msg, "tip": tip}, status_code=400)

    conditions = []
    if filter_status:
        conditions.append(Ticket.status == filter_status)
    if filter_created_after:
        conditions.append(Ticket.created_at >= filter_created_after)
    if filter_created_before:
        conditions.append(Ticket.created_at <= filter_created_before)
    if search:
        pattern = f"%{search}%"
        conditions.append(
            Ticket.title.ilike(pattern) | Ticket.description.ilike(pattern)
        )
    for tag in tags:
        conditions.append(
            Ticket.id.is_in(
                TagsOnTickets.select(TagsOnTickets.ticket).where(
                    TagsOnTickets.tag.name == tag
                )
            )
        )
    if category:
        conditions.append(Ticket.category_tag._.slug == category)
    if assigned_to:
        if assigned_to.lower() in ("none", "unassigned"):
            conditions.append(Ticket.assigned_to == None)  # noqa: E711
        else:
            conditions.append(Ticket.assigned_to.slack_id == assigned_to)
    if opened_by:
        conditions.append(Ticket.opened_by.slack_id == opened_by)

    count_query = Ticket.count()
    for condition in conditions:
        count_query = count_query.where(condition)
    total = await count_query

    query = Ticket.select(
        *Ticket.all_columns(),
        *Ticket.opened_by._.all_columns(),
        *Ticket.closed_by._.all_columns(),
        *Ticket.assigned_to._.all_columns(),
        *Ticket.reopened_by._.all_columns(),
        *Ticket.category_tag._.all_columns(),
        Ticket.team_tags(TeamTag.name),
    ).output(nested=True)
    for condition in conditions:
        query = query.where(condition)
    query = query.order_by(SORT_COLUMNS[sort], ascending=order != "desc")
    if limit is not None:
        query = query.limit(limit)
    if offset:
        query = query.offset(offset)

    tickets = await query

    return JSONResponse(
        [ticket_to_json(t, include_description=include_description) for t in tickets],
        headers={"X-Total-Count": str(total)},
    )
