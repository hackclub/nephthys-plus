import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from slack_sdk.errors import SlackApiError
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from nephthys.api import web_tickets
from nephthys.events.message_creation import get_web_reply_user
from nephthys.utils.env import env

OWNER = SimpleNamespace(id=7, slack_id="U_SITE")
TICKET = SimpleNamespace(id=1, msg_ts="100.000001")


def make_client(
    monkeypatch,
    owner: object = OWNER,
    ticket: object = TICKET,
    visitor=None,
    send_as_me=False,
    user_token=None,
):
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
    names = {"U_SITE": "Site Owner", "U_ORPHEUS": "orpheus"}

    async def profile(slack_id):
        return SimpleNamespace(
            display_name=lambda: names[slack_id],
            profile_pic_512x=lambda: f"https://pics/{slack_id}.png",
        )

    lookup = SimpleNamespace(first=AsyncMock(return_value=ticket))
    monkeypatch.setattr(env, "slack_client", slack)
    monkeypatch.setattr(env, "slack_help_channel", "C_HELP")
    key = SimpleNamespace(user=7, send_as_me=send_as_me) if owner else None
    monkeypatch.setattr(web_tickets, "request_api_key", AsyncMock(return_value=key))
    owner_lookup = SimpleNamespace(first=AsyncMock(return_value=owner))
    monkeypatch.setattr(
        web_tickets.User,
        "objects",
        lambda: SimpleNamespace(where=lambda _: owner_lookup),
    )
    monkeypatch.setattr(env, "helper_oauth", True)
    monkeypatch.setattr(
        web_tickets.helper_oauth, "get_token", AsyncMock(return_value=user_token)
    )
    monkeypatch.setattr(web_tickets.helper_oauth, "forget_token", AsyncMock())
    monkeypatch.setattr(
        web_tickets, "visitor_slack_id", AsyncMock(return_value=visitor)
    )
    monkeypatch.setattr(web_tickets, "get_user_profile", profile)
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
    assert res.json() == {"ts": "200.000001", "sent_as": "bot"}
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


def web_reply(app_id: str | None) -> dict:
    return {
        "bot_id": "B1",
        "app_id": app_id,
        "thread_ts": "100.000001",
        "metadata": {
            "event_type": "nephthys_plus_web_reply",
            "event_payload": {"source_user_id": "U_SITE"},
        },
    }


def test_web_reply_counts_as_the_author(monkeypatch):
    monkeypatch.setattr(env, "slack_app_id", "A_NEPH")
    assert get_web_reply_user(web_reply("A_NEPH")) == "U_SITE"
    assert get_web_reply_user({"bot_id": "B1", "thread_ts": "1"}) is None


def test_someone_elses_app_cannot_claim_to_be_a_helper(monkeypatch):
    monkeypatch.setattr(env, "slack_app_id", "A_NEPH")
    assert get_web_reply_user(web_reply("A_IMPOSTOR")) is None
    assert get_web_reply_user(web_reply(None)) is None
    imposter_edit = {"message": {**web_reply("A_IMPOSTOR"), "ts": "2"}}
    assert get_web_reply_user(imposter_edit) is None


def test_no_metadata_trusted_before_startup(monkeypatch):
    monkeypatch.setattr(env, "slack_app_id", None)
    assert get_web_reply_user(web_reply(None)) is None


def test_signed_in_visitor_asks_as_themselves(monkeypatch):
    client, slack = make_client(monkeypatch, visitor="U_ORPHEUS")
    res = client.post("/api/tickets", json={"text": "halp", "name": "Imposter"})
    assert res.status_code == 201
    sent = slack.chat_postMessage.call_args.kwargs
    assert sent["username"] == "orpheus"
    assert sent["icon_url"] == "https://pics/U_ORPHEUS.png"
    assert sent["text"] == "halp\n\n_<@U_ORPHEUS> asked this on Site Owner's website_"
    assert sent["metadata"]["event_payload"]["source_user_id"] == "U_ORPHEUS"


def test_visitor_reply_skips_the_mention(monkeypatch):
    client, slack = make_client(monkeypatch, visitor="U_ORPHEUS")
    res = client.post("/api/ticket/messages?ts=100.000001", json={"text": "ty!"})
    assert res.status_code == 201
    sent = slack.chat_postMessage.call_args.kwargs
    assert (sent["text"], sent["username"]) == ("ty!", "orpheus")
    assert sent["metadata"]["event_payload"] == {"source_user_id": "U_ORPHEUS"}


def test_hca_token_hca_wont_vouch_for_is_refused(monkeypatch):
    client, slack = make_client(monkeypatch)
    monkeypatch.setattr(
        web_tickets,
        "visitor_slack_id",
        AsyncMock(side_effect=web_tickets.BadVisitorToken()),
    )
    res = client.post("/api/tickets", json={"text": "hi"})
    assert res.status_code == 401
    assert res.json() == {"error": "invalid_hca_token"}
    slack.chat_postMessage.assert_not_called()


class FakeHCA:
    def __init__(self, status, body):
        self.status, self.body, self.seen = status, body, None

    def get(self, url, headers):
        self.seen = (url, headers)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def json(self):
        return self.body


def ask_hca(monkeypatch, hca, token: str | None = "hca_tok"):
    monkeypatch.setattr(env, "session", hca, raising=False)
    monkeypatch.setattr(env, "hca", None)
    req = SimpleNamespace(headers={"x-hack-club-auth": token} if token else {})
    return asyncio.run(web_tickets.visitor_slack_id(req))  # type: ignore[arg-type]


def test_hca_vouches_for_the_visitor(monkeypatch):
    hca = FakeHCA(200, {"identity": {"slack_id": "U_ORPHEUS"}})
    assert ask_hca(monkeypatch, hca) == "U_ORPHEUS"
    assert hca.seen == (
        "https://auth.hackclub.com/api/v1/me",
        {"Authorization": "Bearer hca_tok"},
    )


def test_no_header_means_no_visitor(monkeypatch):
    assert ask_hca(monkeypatch, FakeHCA(500, {}), token=None) is None


def test_expired_or_slackless_hca_tokens_bounce(monkeypatch):
    for hca in (FakeHCA(401, {}), FakeHCA(200, {"identity": {"slack_id": None}})):
        try:
            ask_hca(monkeypatch, hca)
        except web_tickets.BadVisitorToken:
            continue
        raise AssertionError("HCA didn't vouch, so neither should we")


def test_personal_key_tags_its_owner(monkeypatch):
    client, slack = make_client(monkeypatch)
    client.post("/api/tickets", json={"text": "halp"})
    sent = slack.chat_postMessage.call_args.kwargs
    assert sent["username"] == "Site Owner"
    assert sent["text"] == "halp\n\n_<@U_SITE> asked this through the Nephthys API_"


def test_send_as_me_posts_from_their_own_account(monkeypatch):
    client, slack = make_client(monkeypatch, send_as_me=True, user_token="xoxp-me")
    res = client.post("/api/tickets", json={"text": "<!here> halp", "name": "ignored"})
    assert res.json() == {"ts": "200.000001", "sent_as": "user"}
    sent = slack.chat_postMessage.call_args.kwargs
    assert sent["token"] == "xoxp-me"
    assert sent["text"] == "&lt;!here&gt; halp"
    assert "username" not in sent and "icon_url" not in sent
    assert sent["metadata"]["event_payload"]["source_user_id"] == "U_SITE"


def test_send_as_me_without_slack_connected_falls_back_to_the_bot(monkeypatch):
    client, slack = make_client(monkeypatch, send_as_me=True, user_token=None)
    res = client.post("/api/tickets", json={"text": "halp"})
    assert res.json()["sent_as"] == "bot"
    assert "token" not in slack.chat_postMessage.call_args.kwargs


def mocked(fn) -> AsyncMock:
    assert isinstance(fn, AsyncMock)
    return fn


def slack_says(error):
    return SlackApiError(error, SimpleNamespace(get=lambda k: error, data={}))


def test_revoked_token_is_forgotten_and_the_bot_steps_in(monkeypatch):
    client, slack = make_client(monkeypatch, send_as_me=True, user_token="xoxp-dead")
    slack.chat_postMessage.side_effect = [
        slack_says("token_revoked"),
        {"ts": "200.000002"},
    ]
    res = client.post("/api/tickets", json={"text": "halp"})
    assert res.json() == {"ts": "200.000002", "sent_as": "bot"}
    mocked(web_tickets.helper_oauth.forget_token).assert_awaited_once_with("U_SITE")


def test_not_in_help_channel_keeps_the_token(monkeypatch):
    client, slack = make_client(monkeypatch, send_as_me=True, user_token="xoxp-me")
    slack.chat_postMessage.side_effect = [
        slack_says("not_in_channel"),
        {"ts": "200.000002"},
    ]
    assert client.post("/api/tickets", json={"text": "halp"}).json()["sent_as"] == "bot"
    mocked(web_tickets.helper_oauth.forget_token).assert_not_called()


def test_visitor_with_send_as_me_key_posts_as_the_visitor(monkeypatch):
    client, slack = make_client(
        monkeypatch, visitor="U_ORPHEUS", send_as_me=True, user_token="xoxp-orph"
    )
    client.post("/api/ticket/messages?ts=100.000001", json={"text": "ty"})
    mocked(web_tickets.helper_oauth.get_token).assert_awaited_once_with("U_ORPHEUS")
    assert slack.chat_postMessage.call_args.kwargs["thread_ts"] == "100.000001"


def test_oauth_state_remembers_where_to_go_back(monkeypatch):
    monkeypatch.setattr(env, "slack_client_secret", "shh")
    from urllib.parse import parse_qs, urlparse

    from nephthys.utils import helper_oauth

    def state(url):
        return parse_qs(urlparse(url).query)["state"][0]

    with_next = state(helper_oauth.authorize_url("U1", "/lobby/api_keys"))
    assert helper_oauth.read_state(with_next) == ("U1", "/lobby/api_keys")
    assert helper_oauth.read_state(state(helper_oauth.authorize_url("U1"))) == (
        "U1",
        None,
    )
