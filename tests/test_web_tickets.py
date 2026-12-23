from types import SimpleNamespace
from unittest.mock import AsyncMock

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from nephthys.api import web_tickets
from nephthys.events.message_creation import get_web_reply_user
from nephthys.utils.env import env

OWNER = SimpleNamespace(id=7, slack_id="U_SITE")
TICKET = SimpleNamespace(id=1, msg_ts="100.000001")


def make_client(monkeypatch, owner: object = OWNER, ticket: object = TICKET):
    slack = SimpleNamespace(
        chat_postMessage=AsyncMock(return_value={"ts": "200.000001"}),
        conversations_replies=AsyncMock(
            return_value={
                "messages": [
                    {
                        "ts": "100.000001",
                        "bot_id": "B1",
                        "text": "help",
                        "metadata": {
                            "event_type": "nephthys_plus_forward",
                            "event_payload": {
                                "source_user_id": "U_SITE",
                                "ticket": True,
                            },
                        },
                    },
                    {"ts": "100.000002", "bot_id": "B1", "text": "someone will help"},
                    {
                        "ts": "100.000003",
                        "user": "U_HEIDI",
                        "text": "try turning it off",
                    },
                ]
            }
        ),
    )
    profile = SimpleNamespace(
        display_name=lambda: "Site Owner", profile_pic_512x=lambda: None
    )
    lookup = SimpleNamespace(first=AsyncMock(return_value=ticket))
    monkeypatch.setattr(env, "slack_client", slack)
    monkeypatch.setattr(env, "slack_help_channel", "C_HELP")
    monkeypatch.setattr(web_tickets, "api_key_owner", AsyncMock(return_value=owner))
    monkeypatch.setattr(
        web_tickets, "get_user_profile", AsyncMock(return_value=profile)
    )
    monkeypatch.setattr(
        web_tickets.Ticket, "objects", lambda: SimpleNamespace(where=lambda _: lookup)
    )
    app = Starlette(
        routes=[
            Route("/api/tickets", web_tickets.create_ticket, methods=["POST"]),
            Route(
                "/api/ticket/messages",
                web_tickets.ticket_messages,
                methods=["GET", "POST"],
            ),
        ]
    )
    return TestClient(app), slack


def test_new_ticket_cannot_ping_the_whole_channel(monkeypatch):
    client, slack = make_client(monkeypatch)
    res = client.post(
        "/api/tickets", json={"text": "<!channel> halp & such", "name": "Orpheus"}
    )
    assert res.status_code == 201
    assert res.json() == {"ts": "200.000001"}
    sent = slack.chat_postMessage.call_args.kwargs
    assert sent["text"] == "&lt;!channel&gt; halp &amp; such"
    assert sent["username"] == "Orpheus via Site Owner"
    assert sent["thread_ts"] is None
    assert sent["metadata"]["event_type"] == "nephthys_plus_forward"
    assert sent["metadata"]["event_payload"] == {
        "source_user_id": "U_SITE",
        "ticket": True,
    }


def test_no_key_no_ticket(monkeypatch):
    client, slack = make_client(monkeypatch, owner=None)
    assert client.post("/api/tickets", json={"text": "hi"}).status_code == 401
    assert client.get("/api/ticket/messages?ts=100.000001").status_code == 401
    slack.chat_postMessage.assert_not_called()


def test_blank_question_is_rejected(monkeypatch):
    client, slack = make_client(monkeypatch)
    assert client.post("/api/tickets", json={"text": "   "}).status_code == 400
    assert client.post("/api/tickets", content=b"not json").status_code == 400
    slack.chat_postMessage.assert_not_called()


def test_someone_elses_ticket_is_invisible(monkeypatch):
    client, slack = make_client(monkeypatch, ticket=None)
    assert client.get("/api/ticket/messages?ts=100.000001").status_code == 404
    assert (
        client.post(
            "/api/ticket/messages?ts=100.000001", json={"text": "hi"}
        ).status_code
        == 404
    )
    slack.conversations_replies.assert_not_called()
    slack.chat_postMessage.assert_not_called()


def test_thread_reads_back_with_authors(monkeypatch):
    client, _ = make_client(monkeypatch)
    messages = client.get("/api/ticket/messages?ts=100.000001").json()
    assert [(m["user"], m["from_author"], m["bot"]) for m in messages] == [
        ("U_SITE", True, False),
        (None, False, True),
        ("U_HEIDI", False, False),
    ]


def test_reply_lands_in_the_thread_as_the_author(monkeypatch):
    client, slack = make_client(monkeypatch)
    res = client.post(
        "/api/ticket/messages?ts=100.000001", json={"text": "still broken"}
    )
    assert res.status_code == 201
    sent = slack.chat_postMessage.call_args.kwargs
    assert sent["thread_ts"] == "100.000001"
    assert sent["username"] == "Site Owner"
    assert sent["metadata"] == {
        "event_type": "nephthys_plus_web_reply",
        "event_payload": {"source_user_id": "U_SITE"},
    }


def test_web_reply_counts_as_the_author():
    event = {
        "bot_id": "B1",
        "thread_ts": "100.000001",
        "metadata": {
            "event_type": "nephthys_plus_web_reply",
            "event_payload": {"source_user_id": "U_SITE"},
        },
    }
    assert get_web_reply_user(event) == "U_SITE"
    assert get_web_reply_user({"bot_id": "B1", "thread_ts": "1"}) is None
