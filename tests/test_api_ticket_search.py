import asyncio
import hashlib
from datetime import datetime
from datetime import UTC

import pytest
from piccolo.engine.sqlite import SQLiteEngine
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from nephthys.api.auth import InvalidAPIKeyError
from nephthys.api.ticket import ticket_info
from nephthys.api.ticket_notes import create_note
from nephthys.api.ticket_notes import delete_note
from nephthys.api.ticket_notes import notes_list
from nephthys.api.tickets import tickets_list
from nephthys.database.enums import TicketStatus
from nephthys.database.tables import APIKey
from nephthys.database.tables import CategoryTag
from nephthys.database.tables import QuestionTag
from nephthys.database.tables import TagsOnTickets
from nephthys.database.tables import TeamTag
from nephthys.database.tables import Ticket
from nephthys.database.tables import TicketNote
from nephthys.database.tables import User

HELPER_KEY = "sk_neph_helperkey"
OTHER_KEY = "sk_neph_otherkey"
ADMIN_KEY = "sk_neph_adminkey"


def invalid_api_key(req, exc):
    from starlette.responses import JSONResponse

    return JSONResponse({"error": "invalid_api_key"}, status_code=401)


@pytest.fixture
def client(monkeypatch, tmp_path):
    engine = SQLiteEngine(path=str(tmp_path / "tickets.db"))
    tables = (
        User,
        CategoryTag,
        QuestionTag,
        TeamTag,
        Ticket,
        APIKey,
        TicketNote,
        TagsOnTickets,
    )
    for table in tables:
        monkeypatch.setattr(table._meta, "_db", engine)
    for table in (User, CategoryTag, QuestionTag, TeamTag, Ticket, APIKey, TicketNote):
        table.create_table().run_sync()
    TagsOnTickets.raw(
        "CREATE TABLE tags_on_tickets ("
        "ticketId INTEGER NOT NULL, tagId INTEGER NOT NULL, "
        "assignedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "PRIMARY KEY (ticketId, tagId))"
    ).run_sync()

    async def seed():
        helper = User(slack_id="U1", username="helper1", helper=True)
        await helper.save()
        poster = User(slack_id="U2", username="poster", helper=False)
        await poster.save()
        admin = User(slack_id="U3", username="admin", helper=True, admin=True)
        await admin.save()

        identity = CategoryTag(name="Identity", slug="identity")
        await identity.save()
        shipping = CategoryTag(name="Shipping", slug="shipping")
        await shipping.save()
        identity_team = TeamTag(name="Identity Team")
        await identity_team.save()
        shipwrights = TeamTag(name="Shipwrights")
        await shipwrights.save()

        t1 = Ticket(
            title="Cannot verify identity",
            description="my id photo was rejected",
            msg_ts="1.0",
            ticket_ts="1.0",
            opened_by=helper.id,
            status=TicketStatus.OPEN,
            createdAt=datetime(2026, 12, 1, tzinfo=UTC),
            category_tag=identity.id,
            assigned_to=poster.id,
        )
        await t1.save()
        t2 = Ticket(
            title="How do I ship",
            description="ship project please",
            msg_ts="2.0",
            ticket_ts="2.0",
            opened_by=poster.id,
            status=TicketStatus.CLOSED,
            createdAt=datetime(2026, 12, 5, tzinfo=UTC),
            closedAt=datetime(2026, 12, 6, tzinfo=UTC),
            category_tag=shipping.id,
        )
        await t2.save()
        t3 = Ticket(
            title="Hungry",
            description="where snacks",
            msg_ts="3.0",
            ticket_ts="3.0",
            opened_by=poster.id,
            status=TicketStatus.OPEN,
            createdAt=datetime(2026, 12, 10, tzinfo=UTC),
        )
        await t3.save()

        await TagsOnTickets(ticket=t1.id, tag=identity_team.id).save()
        await TagsOnTickets(ticket=t2.id, tag=shipwrights.id).save()
        await TagsOnTickets(ticket=t3.id, tag=identity_team.id).save()

        for label, user_id, key in (
            ("helper", helper.id, HELPER_KEY),
            ("poster", poster.id, OTHER_KEY),
            ("admin", admin.id, ADMIN_KEY),
        ):
            await APIKey(
                label=label,
                user=user_id,
                api_key_hash=hashlib.sha256(key.encode()).digest(),
                api_key_censored=key[:12] + "..." + key[-4:],
            ).save()

    asyncio.run(seed())

    app = Starlette(
        routes=[
            Route("/api/tickets", tickets_list),
            Route("/api/ticket", ticket_info),
            Route("/api/ticket/notes", notes_list, methods=["GET"]),
            Route("/api/ticket/notes", create_note, methods=["POST"]),
            Route("/api/ticket/notes", delete_note, methods=["DELETE"]),
        ],
        exception_handlers={InvalidAPIKeyError: invalid_api_key},
    )
    with TestClient(app) as test_client:
        yield test_client


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_broad_query_still_rejected_but_search_is_allowed(client):
    assert client.get("/api/tickets").status_code == 400
    assert client.get("/api/tickets", params={"status": "closed"}).status_code == 400
    resp = client.get("/api/tickets", params={"q": "ship"})
    assert resp.status_code == 200
    assert [t["id"] for t in resp.json()] == [2]


def test_search_matches_title_and_description(client):
    titled = client.get("/api/tickets", params={"q": "identity"})
    assert [t["id"] for t in titled.json()] == [1]
    assert "description" not in titled.json()[0]
    described = client.get("/api/tickets", params={"q": "snacks"})
    assert [t["id"] for t in described.json()] == [3]
    authed = client.get("/api/tickets", params={"q": "photo"}, headers=auth(HELPER_KEY))
    assert [t["id"] for t in authed.json()] == [1]
    assert authed.json()[0]["description"] == "my id photo was rejected"


def test_filters_combine(client):
    params = {"status": "open", "category": "identity"}
    assert [t["id"] for t in client.get("/api/tickets", params=params).json()] == [1]
    assert [
        t["id"] for t in client.get("/api/tickets", params={"opened_by": "U2"}).json()
    ] == [2, 3]
    assert [
        t["id"] for t in client.get("/api/tickets", params={"assigned_to": "U2"}).json()
    ] == [1]
    assert [
        t["id"]
        for t in client.get("/api/tickets", params={"assigned_to": "none"}).json()
    ] == [2, 3]
    assert [
        t["id"]
        for t in client.get("/api/tickets", params={"tag": "Shipwrights"}).json()
    ] == [2]
    two_tags = client.get(
        "/api/tickets", params=[("tag", "Identity Team"), ("tag", "Shipwrights")]
    )
    assert two_tags.json() == []
    assert [
        t["id"]
        for t in client.get("/api/tickets", params={"tag": "Identity Team"}).json()
    ] == [1, 3]


def test_pagination_sorting_and_total_header(client):
    resp = client.get(
        "/api/tickets",
        params={"status": "open", "sort": "created_at", "order": "desc", "limit": 1},
    )
    assert resp.status_code == 200
    assert resp.headers["X-Total-Count"] == "2"
    assert [t["id"] for t in resp.json()] == [3]
    page2 = client.get(
        "/api/tickets",
        params={
            "status": "open",
            "sort": "created_at",
            "order": "desc",
            "limit": 1,
            "offset": 1,
        },
    )
    assert page2.headers["X-Total-Count"] == "2"
    assert [t["id"] for t in page2.json()] == [1]


@pytest.mark.parametrize(
    "params",
    [
        {"status": "nope"},
        {"since": "not-a-date"},
        {"q": "x", "sort": "title"},
        {"q": "x", "order": "sideways"},
        {"q": "x", "limit": "0"},
        {"q": "x", "limit": "abc"},
        {"q": "x", "limit": "1001"},
        {"q": "x", "offset": "-1"},
    ],
)
def test_invalid_parameters(client, params):
    assert client.get("/api/tickets", params=params).status_code == 400


def test_notes_require_authentication(client):
    assert client.get("/api/ticket/notes", params={"ticket_id": 1}).status_code == 401
    resp = client.get(
        "/api/ticket/notes", params={"ticket_id": 1}, headers=auth("sk_neph_bad")
    )
    assert resp.status_code == 401
    assert resp.json()["error"] == "invalid_api_key"
    assert (
        client.post(
            "/api/ticket/notes", json={"ticket_id": 1, "text": "hi"}
        ).status_code
        == 401
    )
    assert client.delete("/api/ticket/notes", params={"id": 1}).status_code == 401


def test_notes_lifecycle(client):
    created = client.post(
        "/api/ticket/notes",
        json={"ticket_id": 1, "text": "  checked their account  "},
        headers=auth(HELPER_KEY),
    )
    assert created.status_code == 201
    note = created.json()
    assert note["text"] == "checked their account"
    assert note["ticket_id"] == 1
    assert note["author"]["slack_id"] == "U1"
    assert note["author"]["username"] == "helper1"
    note_id = note["id"]

    listed = client.get(
        "/api/ticket/notes", params={"ticket_id": 1}, headers=auth(OTHER_KEY)
    )
    assert listed.status_code == 200
    assert [n["id"] for n in listed.json()] == [note_id]

    anonymous = client.get("/api/ticket", params={"id": 1})
    assert anonymous.status_code == 200
    assert "notes" not in anonymous.json()
    detailed = client.get("/api/ticket", params={"id": 1}, headers=auth(HELPER_KEY))
    assert detailed.status_code == 200
    assert [n["id"] for n in detailed.json()["notes"]] == [note_id]

    forbidden = client.delete(
        "/api/ticket/notes", params={"id": note_id}, headers=auth(OTHER_KEY)
    )
    assert forbidden.status_code == 403
    deleted = client.delete(
        "/api/ticket/notes", params={"id": note_id}, headers=auth(HELPER_KEY)
    )
    assert deleted.status_code == 204
    missing = client.delete(
        "/api/ticket/notes", params={"id": note_id}, headers=auth(HELPER_KEY)
    )
    assert missing.status_code == 404
    after = client.get(
        "/api/ticket/notes", params={"ticket_id": 1}, headers=auth(HELPER_KEY)
    )
    assert after.json() == []


def test_admin_can_delete_any_note_and_validation(client):
    created = client.post(
        "/api/ticket/notes",
        json={"ticket_id": 1, "text": "helper note"},
        headers=auth(HELPER_KEY),
    )
    note_id = created.json()["id"]
    deleted = client.delete(
        "/api/ticket/notes", params={"id": note_id}, headers=auth(ADMIN_KEY)
    )
    assert deleted.status_code == 204

    for path in [
        client.post(
            "/api/ticket/notes",
            json={"ticket_id": 1, "text": " "},
            headers=auth(HELPER_KEY),
        ),
        client.post(
            "/api/ticket/notes",
            json={"ticket_id": 999, "text": "hi"},
            headers=auth(HELPER_KEY),
        ),
        client.post(
            "/api/ticket/notes",
            json={"ticket_id": "x", "text": "hi"},
            headers=auth(HELPER_KEY),
        ),
        client.post(
            "/api/ticket/notes",
            content="not json",
            headers={**auth(HELPER_KEY), "Content-Type": "application/json"},
        ),
        client.post(
            "/api/ticket/notes",
            json={"ticket_id": 1, "text": "x" * 10001},
            headers=auth(HELPER_KEY),
        ),
        client.get("/api/ticket/notes", headers=auth(HELPER_KEY)),
        client.get(
            "/api/ticket/notes", params={"ticket_id": 999}, headers=auth(HELPER_KEY)
        ),
    ]:
        assert path.status_code == 400 or path.status_code == 404
    assert (
        client.post(
            "/api/ticket/notes",
            json={"ticket_id": 999, "text": "hi"},
            headers=auth(HELPER_KEY),
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/ticket/notes",
            json={"ticket_id": 1, "text": "x" * 10001},
            headers=auth(HELPER_KEY),
        ).status_code
        == 400
    )
