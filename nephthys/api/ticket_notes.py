from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.responses import Response

from nephthys.api.auth import authenticate_user
from nephthys.api.ticket import note_to_json
from nephthys.database.tables import Ticket
from nephthys.database.tables import TicketNote

MAX_NOTE_LENGTH = 10000


def authentication_required() -> JSONResponse:
    return JSONResponse(
        {"error": "authentication_required"},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def ticket_exists(ticket_id: int) -> bool:
    return bool(await Ticket.count().where(Ticket.id == ticket_id))


async def notes_list(req: Request):
    user = await authenticate_user(req)
    if user is None:
        return authentication_required()

    try:
        ticket_id = int(req.query_params["ticket_id"])
    except (KeyError, ValueError):
        return JSONResponse({"error": "invalid_ticket_id"}, status_code=400)

    if not await ticket_exists(ticket_id):
        return JSONResponse({"error": "ticket_not_found"}, status_code=404)

    notes = (
        await TicketNote.select(
            TicketNote.id,
            TicketNote.text,
            TicketNote.created_at,
            *TicketNote.author._.all_columns(),
        )
        .output(nested=True)
        .where(TicketNote.ticket == ticket_id)
        .order_by(TicketNote.created_at)
    )
    return JSONResponse([note_to_json(n, ticket_id=ticket_id) for n in notes])


async def create_note(req: Request):
    user = await authenticate_user(req)
    if user is None:
        return authentication_required()

    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "invalid_json"}, status_code=400)

    try:
        ticket_id = int(body["ticket_id"])
    except (KeyError, TypeError, ValueError):
        return JSONResponse({"error": "invalid_ticket_id"}, status_code=400)

    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return JSONResponse({"error": "invalid_text"}, status_code=400)
    text = text.strip()
    if len(text) > MAX_NOTE_LENGTH:
        return JSONResponse(
            {"error": "note_too_long", "max_length": MAX_NOTE_LENGTH},
            status_code=400,
        )

    if not await ticket_exists(ticket_id):
        return JSONResponse({"error": "ticket_not_found"}, status_code=404)

    note = TicketNote(ticket=ticket_id, author=user.id, text=text)
    await note.save()

    created = (
        await TicketNote.select(
            TicketNote.id,
            TicketNote.text,
            TicketNote.created_at,
            *TicketNote.author._.all_columns(),
        )
        .output(nested=True)
        .where(TicketNote.id == note.id)
        .first()
    )
    if not created:
        return JSONResponse({"error": "note_not_found"}, status_code=500)
    return JSONResponse(note_to_json(created, ticket_id=ticket_id), status_code=201)


async def delete_note(req: Request):
    user = await authenticate_user(req)
    if user is None:
        return authentication_required()

    try:
        note_id = int(req.query_params["id"])
    except (KeyError, ValueError):
        return JSONResponse({"error": "invalid_note_id"}, status_code=400)

    note = await TicketNote.objects().where(TicketNote.id == note_id).first()
    if not note:
        return JSONResponse({"error": "note_not_found"}, status_code=404)
    if note.author != user.id and not user.admin:
        return JSONResponse({"error": "not_allowed"}, status_code=403)

    await TicketNote.delete().where(TicketNote.id == note_id)
    return Response(status_code=204)
