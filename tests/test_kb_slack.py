import hashlib
import hmac
import json

from nephthys.utils.kb_signature import verify_signature
from nephthys.views import knowledge as views


def _sign(secret: str, t: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256)
    return f"t={t},v1={mac.hexdigest()}"


def test_signature_accepts_valid_and_rejects_tampering():
    body = b'{"type":"proposal.created"}'
    header = _sign("s3cret", 1000, body)
    assert verify_signature("s3cret", header, body, now=1000)
    assert not verify_signature("s3cret", header, body + b" ", now=1000)
    assert not verify_signature("other", header, body, now=1000)
    assert not verify_signature("s3cret", None, body, now=1000)
    assert not verify_signature("s3cret", "garbage", body, now=1000)


def test_signature_rejects_old_timestamps():
    body = b"{}"
    assert not verify_signature("s", _sign("s", 1000, body), body, now=1000 + 301)


PROPOSAL = {
    "id": 7,
    "space": "summer-of-making",
    "kind": "create",
    "entry_id": None,
    "question": "Can I ping <!channel>?",
    "answer": "No <@U999> & no <https://evil|links>",
    "url": None,
    "visibility": "internal",
    "note": None,
    "status": "pending",
    "current": None,
    "proposed_by": {"id": 1, "name": "Ada", "identities": ["slack:U0123"]},
    "reviewed_by": None,
    "review_note": None,
}


def _text(blocks: list[dict]) -> str:
    return json.dumps(blocks)


def test_user_text_is_escaped():
    text = _text(views.proposal_blocks(PROPOSAL, review_buttons=True))
    assert "<!channel>" not in text
    assert "<@U999>" in text
    assert "&lt;!channel&gt;" in text
    # The proposer is a real mention, built from their identity
    assert "<@U0123>" in text


def test_pending_proposal_has_review_buttons():
    blocks = views.proposal_blocks(PROPOSAL, review_buttons=True)
    actions = [b for b in blocks if b["type"] == "actions"][0]["elements"]
    assert [a["action_id"] for a in actions] == ["kb-approve", "kb-edit", "kb-reject"]
    assert views.parse_value(actions[0]["value"]) == ("summer-of-making", 7)


def test_handled_proposal_shows_outcome_not_buttons():
    done = PROPOSAL | {
        "status": "rejected",
        "reviewed_by": {"identities": ["slack:U0456"]},
        "review_note": "Already in the FAQ",
    }
    blocks = views.proposal_blocks(done, review_buttons=True)
    assert not [b for b in blocks if b["type"] == "actions"]
    assert "Rejected by <@U0456>" in _text(blocks)


def test_update_shows_before_and_after():
    update = PROPOSAL | {
        "kind": "update",
        "entry_id": 3,
        "question": None,
        "answer": "Two weeks",
        "visibility": None,
        "current": {
            "question": "How long?",
            "answer": "One week",
            "url": None,
            "visibility": "public",
        },
    }
    text = _text(views.proposal_blocks(update, review_buttons=False))
    assert "Answer now" in text and "One week" in text
    assert "Answer proposed" in text and "Two weeks" in text
    assert "Question now" not in text


def test_long_text_is_clipped_to_slack_limits():
    huge = PROPOSAL | {"answer": "x" * 10000}
    for block in views.proposal_blocks(huge, review_buttons=True):
        if block["type"] == "section":
            assert len(block["text"]["text"]) <= 3000


def test_form_value_reads_each_input_kind():
    values = {
        "question": {"question": {"type": "plain_text_input", "value": "  Hi?  "}},
        "url": {"url": {"type": "plain_text_input", "value": None}},
        "space": {
            "space": {"type": "static_select", "selected_option": {"value": "som"}}
        },
        "users": {"users": {"type": "multi_users_select", "selected_users": ["U1"]}},
    }
    assert views.form_value(values, "question") == "Hi?"
    assert views.form_value(values, "url") is None
    assert views.form_value(values, "space") == "som"
    assert views.form_value(values, "users") == ["U1"]
    assert views.form_value(values, "missing") is None


def test_propose_modal_carries_kind_and_entry():
    entry = {
        "id": 3,
        "space": "som",
        "question": "Q",
        "answer": "A",
        "url": None,
        "visibility": "public",
    }
    modal = views.propose_modal(["som"], "som", kind="archive", entry=entry)
    assert json.loads(modal["private_metadata"]) == {
        "kind": "archive",
        "entry_id": 3,
        "space": "som",
    }
    assert not [b for b in modal["blocks"] if b.get("block_id") == "answer"]
    assert len(modal["title"]["text"]) <= 24


def test_channels_and_people_render_but_channel_wide_pings_do_not():
    text = "ask <@U1> in <#C1> <!subteam^S1> <!channel> <b>"
    assert views.esc(text) == (
        "ask <@U1> in <#C1> <!subteam^S1> &lt;!channel&gt; &lt;b&gt;"
    )


def test_rich_text_fields_keep_mentions():
    elements = [
        {"type": "text", "text": "a < b & see "},
        {"type": "channel", "channel_id": "C1"},
        {"type": "text", "text": " "},
        {"type": "user", "user_id": "U1"},
        {"type": "text", "text": " "},
        {"type": "broadcast", "range": "here"},
        {"type": "text", "text": " "},
        {"type": "link", "url": "https://x.test/?a=1&copy=2"},
    ]
    value = {
        "type": "rich_text",
        "elements": [{"type": "rich_text_section", "elements": elements}],
    }
    state = {"answer": {"answer": {"rich_text_value": value}}}
    assert views.form_value(state, "answer") == (
        "a < b & see <#C1> <@U1> @here <https://x.test/?a=1&copy=2>"
    )
    field = views.entry_fields(answer="in <#C1>")[1]["element"]
    assert field["type"] == "rich_text_input"
    assert field["initial_value"]["elements"][0]["elements"][1] == {
        "type": "channel",
        "channel_id": "C1",
    }


def test_approved_proposal_can_be_edited_or_deleted():
    done = PROPOSAL | {"status": "approved", "result_entry_id": 3}
    blocks = views.proposal_blocks(done, review_buttons=False)
    actions = [b for b in blocks if b["type"] == "actions"][0]["elements"]
    assert [a["action_id"] for a in actions] == ["kb-entry-edit", "kb-entry-delete"]
    removed = views.proposal_blocks(done | {"kind": "archive"}, review_buttons=False)
    assert not [b for b in removed if b["type"] == "actions"]


def test_entry_modal_edits_or_confirms_deletion():
    entry = {"id": 3, "space": "help", "question": "Q", "answer": "A"}
    edit = views.entry_modal(entry, "help:7", delete=False)
    assert edit["callback_id"] == "kb-entry-save"
    assert [b["block_id"] for b in edit["blocks"] if b["type"] == "input"]
    delete = views.entry_modal(entry, "help:7", delete=True)
    assert delete["callback_id"] == "kb-entry-delete-confirm"
    assert not [b for b in delete["blocks"] if b["type"] == "input"]
