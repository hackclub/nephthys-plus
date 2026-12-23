import asyncio
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from piccolo.engine.sqlite import SQLiteEngine

from nephthys.database.tables import KbProposalMessage
from nephthys.utils import kb_distill
from nephthys.utils.kb_distill import _mentions
from nephthys.utils.kb_distill import parse_json
from nephthys.views.knowledge import proposal_blocks
from nephthys.views.knowledge import reference_link


def test_parse_json_plain_and_wrapped():
    assert parse_json('{"reusable": false, "reason": "personal"}') == {
        "reusable": False,
        "reason": "personal",
    }
    fenced = 'Sure!\n```json\n{"reusable": true, "question": "Q?", "answer": "A"}\n```'
    assert parse_json(fenced) == {"reusable": True, "question": "Q?", "answer": "A"}


def test_parse_json_rejects_garbage():
    assert parse_json(None) is None
    assert parse_json("no json here") is None
    assert parse_json("{not json}") is None
    assert parse_json("[1, 2]") is None


def test_mentions_become_roles():
    names = {"U1": "helper 1", "U2": "poster"}
    text = "ask <@U1> or <@U2|bob>, not <@U9>"
    assert _mentions(text, names) == "ask (helper 1) or (poster), not (someone)"


def test_marked_messages_never_reach_the_ai(monkeypatch):
    messages = [
        {"user": "U1", "text": "How do I ship?"},
        {"user": "U2", "text": "## internal: check their account first"},
        {"user": "U3", "text": "Press Ship."},
        {"user": "U2", "text": "also ## not for the docs"},
    ]

    async def conversations_replies(**_):
        return {"messages": messages}

    async def no_helpers():
        return []

    monkeypatch.setattr(
        kb_distill.env,
        "slack_client",
        SimpleNamespace(conversations_replies=conversations_replies),
    )
    monkeypatch.setattr(
        kb_distill.User,
        "objects",
        lambda: SimpleNamespace(where=lambda *_: no_helpers()),
    )
    # Any: a stand-in with only the fields read_thread uses
    ticket: Any = SimpleNamespace(
        msg_ts="1.0",
        title="Shipping",
        description="How do I ship?",
        opened_by=SimpleNamespace(slack_id="U1"),
    )
    thread = asyncio.run(kb_distill.read_thread(ticket))
    assert thread is not None
    assert "Press Ship." in thread
    assert "internal" not in thread
    assert "not for the docs" not in thread

    # With only marked replies left, there is no answer to learn from
    del messages[2]
    assert asyncio.run(kb_distill.read_thread(ticket)) is None


BOT_PROPOSAL = {
    "id": 7,
    "space": "flavortown",
    "kind": "create",
    "entry_id": None,
    "question": "How do I ship?",
    "answer": "Press Ship.",
    "url": None,
    "visibility": None,
    "note": "From a resolved ticket: shipping",
    "origin": "conversation",
    "reference": "https://hackclub.slack.com/archives/C1/p170000",
    "status": "pending",
    "current": None,
    "proposed_by": None,
    "proposed_via": "nephthys <!channel>",
    "reviewed_by": None,
    "review_note": None,
}


def test_bot_proposal_names_the_bot_and_links_the_thread():
    blob = json.dumps(proposal_blocks(BOT_PROPOSAL, review_buttons=True))
    assert "*nephthys &lt;!channel&gt;*" in blob
    assert "from an answered question" in blob
    assert (
        "<https://hackclub.slack.com/archives/C1/p170000|the thread> in <#C1>" in blob
    )
    assert "<!channel>" not in blob


def test_reference_link_only_for_safe_https_urls():
    assert reference_link({"reference": "ticket-42"}) is None
    assert reference_link({"reference": "javascript:alert(1)"}) is None
    assert reference_link({"reference": "https://x.test/a|<!channel>"}) is None
    assert reference_link({"reference": "https://x.test/a?b=1&c=2"}) == (
        "<https://x.test/a?b=1&amp;c=2|source>"
    )
    # Only Slack message links name a channel, and never a DM's
    assert reference_link(
        {"reference": "https://x.test/archives/C1/p1", "origin": "conversation"}
    ) == ("<https://x.test/archives/C1/p1|the thread>")
    assert reference_link(
        {"reference": "https://hackclub.slack.com/archives/D1/p1"}
    ) == ("<https://hackclub.slack.com/archives/D1/p1|source>")
    assert reference_link(
        {"reference": "https://hackclub.enterprise.slack.com/archives/G0AB/p1"}
    ) == ("<https://hackclub.enterprise.slack.com/archives/G0AB/p1|source> in <#G0AB>")


def test_backfill_proposals_are_not_posted(monkeypatch, tmp_path):
    from nephthys.actions import knowledge as actions

    engine = SQLiteEngine(path=str(tmp_path / "kb.db"))
    monkeypatch.setattr(KbProposalMessage._meta, "_db", engine)
    KbProposalMessage.create_table().run_sync()
    client = SimpleNamespace(
        chat_postMessage=AsyncMock(return_value={"channel": "C_KB", "ts": "1.0"}),
        chat_update=AsyncMock(),
    )
    monkeypatch.setattr(actions.env, "slack_client", client)

    backfilled = {**BOT_PROPOSAL, "id": 8, "note": kb_distill.BACKFILL_NOTE + "x"}
    asyncio.run(actions.show_proposal(backfilled))
    asyncio.run(actions.show_proposal({**backfilled, "status": "approved"}))
    assert client.chat_postMessage.await_count == 0
    assert client.chat_update.await_count == 0

    # A person's proposal whose note happens to start the same way is posted,
    # and so is a new one from a resolved ticket, then updated when handled
    person = {**backfilled, "id": 9, "proposed_by": {"name": "Ada"}}
    asyncio.run(actions.show_proposal(person))
    asyncio.run(actions.show_proposal(BOT_PROPOSAL))
    asyncio.run(actions.show_proposal({**BOT_PROPOSAL, "status": "approved"}))
    assert client.chat_postMessage.await_count == 2
    assert client.chat_update.await_count == 1


def _distill_with(monkeypatch, entries, result):
    sent = {}

    class FakeTicket:
        id = 0
        opened_by = None

        @staticmethod
        def objects(*_):
            async def first():
                return SimpleNamespace(
                    status=kb_distill.TicketStatus.CLOSED, description="How do I ship?"
                )

            return SimpleNamespace(where=lambda *_: SimpleNamespace(first=first))

    async def read_thread(_):
        return "thread"

    async def similar_entries(_):
        return entries

    async def ask_ai(_, found):
        assert found == entries
        return result

    async def propose(_, question, answer, backfill, entry_id):
        sent.update(question=question, entry_id=entry_id)
        return "proposed"

    monkeypatch.setattr(kb_distill, "Ticket", FakeTicket)
    monkeypatch.setattr(kb_distill, "read_thread", read_thread)
    monkeypatch.setattr(kb_distill, "similar_entries", similar_entries)
    monkeypatch.setattr(kb_distill, "ask_ai", ask_ai)
    monkeypatch.setattr(kb_distill, "propose", propose)
    return sent


ENTRIES = [
    {"id": 1, "origin": "conversation", "question": "Q1", "answer": "A1"},
    {"id": 2, "origin": "doc", "question": "Q2", "answer": "A2"},
]


def test_distill_updates_an_editable_entry(monkeypatch):
    update = {
        "reusable": True,
        "action": "update",
        "entry_id": 1,
        "question": "Q1",
        "answer": "A1 and more",
    }
    sent = _distill_with(monkeypatch, ENTRIES, update)
    assert asyncio.run(kb_distill.distill(1)) == "proposed"
    assert sent["entry_id"] == 1


def test_distill_never_updates_a_doc_entry_or_a_stranger(monkeypatch):
    for entry_id in (2, 99, "1"):
        update = {
            "reusable": True,
            "action": "update",
            "entry_id": entry_id,
            "question": "Q",
            "answer": "A",
        }
        _distill_with(monkeypatch, ENTRIES, update)
        assert asyncio.run(kb_distill.distill(1)) == "not reusable"


def test_distill_creates_when_nothing_matches(monkeypatch):
    create = {"reusable": True, "action": "create", "question": "Q", "answer": "A"}
    sent = _distill_with(monkeypatch, ENTRIES, create)
    assert asyncio.run(kb_distill.distill(1)) == "proposed"
    assert sent["entry_id"] is None


def test_existing_entries_say_which_can_be_edited():
    text = kb_distill.entries_text(ENTRIES)
    assert "[entry 1, can be edited]" in text
    assert "[entry 2, cannot be edited]" in text
