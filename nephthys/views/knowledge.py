# Block Kit for the knowledge base: proposal messages, modals, search results.
# Nothing here needs the environment, so it's easy to test.
#
# Everything that came from the knowledge base is user-written text, so it's
# escaped before it goes into mrkdwn: channel, people, group and web links are
# kept, but a proposal containing <!channel> must not ping the channel.
import json
import re
from typing import Any

from nephthys.utils.rich_text import mrkdwn_to_rich_text
from nephthys.utils.rich_text import rich_text_to_mrkdwn

SECTION_LIMIT = 2900
PREVIEW = 500

KIND_LABELS = {
    "create": "add an entry",
    "update": "change an entry",
    "archive": "remove an entry",
}
STATUS_LINES = {
    "approved": ":white_check_mark: Approved",
    "rejected": ":x: Rejected",
    "withdrawn": ":leftwards_arrow_with_hook: Withdrawn",
}


_KEPT = re.compile(
    r"(<(?:#[CG]\w+(?:\|[^<>]*)?|@[UW]\w+|!subteam\^\w+(?:\|[^<>]*)?"
    r"|https?://[^<>\s|]+(?:\|[^<>\n]*)?)>)"
)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def esc(text: str | None) -> str:
    parts = _KEPT.split(text or "")
    return "".join(part if i % 2 else _escape(part) for i, part in enumerate(parts))


def rich_value(value: dict | None) -> str | None:
    """A rich text input as the knowledge base stores it: plain text, with
    Slack's tokens for channels and people."""
    text = re.sub(r"<!(channel|here|everyone)>", r"@\1", rich_text_to_mrkdwn(value))
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&")):
        text = text.replace(entity, char)
    return text or None


def clip(text: str | None, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def quote(text: str | None, limit: int = PREVIEW) -> str:
    return "\n".join(f"> {line}" for line in esc(clip(text, limit)).splitlines()) or ">"


def person_ref(person: dict[str, Any] | None) -> str:
    if not person:
        return "someone"
    for identity in person.get("identities") or []:
        provider, _, external_id = identity.partition(":")
        if provider == "slack":
            return f"<@{external_id}>"
    return esc(person.get("name") or "someone")


def _section(text: str) -> dict:
    return {
        "type": "section",
        "text": {"type": "mrkdwn", "text": clip(text, SECTION_LIMIT)},
    }


def _context(text: str) -> dict:
    return {
        "type": "context",
        "elements": [{"type": "mrkdwn", "text": clip(text, SECTION_LIMIT)}],
    }


def _button(text: str, action_id: str, value: str, style: str | None = None) -> dict:
    button = {
        "type": "button",
        "text": {"type": "plain_text", "text": text, "emoji": True},
        "action_id": action_id,
        "value": value,
    }
    if style:
        button["style"] = style
    return button


def proposal_value(proposal: dict[str, Any]) -> str:
    return f"{proposal['space']}:{proposal['id']}"


def parse_value(value: str) -> tuple[str, int]:
    space, _, proposal_id = value.partition(":")
    return space, int(proposal_id)


def proposer_ref(proposal: dict[str, Any]) -> str:
    """Who proposed it: a person, or for a bot's own proposal, the bot."""
    if proposal.get("proposed_by") or not proposal.get("proposed_via"):
        return person_ref(proposal.get("proposed_by"))
    return f"*{esc(proposal['proposed_via'])}*"


def reference_channel(proposal: dict[str, Any]) -> str | None:
    """The channel a Slack message link in the reference points to, if any."""
    match = re.match(
        r"https://(?:[\w-]+\.)*slack\.com/archives/([CG][A-Z0-9]+)/",
        proposal.get("reference") or "",
    )
    return match.group(1) if match else None


def reference_link(proposal: dict[str, Any]) -> str | None:
    """A link to where a bot found the proposal, if the reference is one, and
    for a Slack message link, the channel it's in (Slack shows its name)."""
    ref = proposal.get("reference") or ""
    if not re.fullmatch(r"https://[^\s<>|]+", ref):
        return None
    label = "the thread" if proposal.get("origin") == "conversation" else "source"
    link = f"<{esc(ref)}|{label}>"
    channel = reference_channel(proposal)
    return f"{link} in <#{channel}>" if channel else link


def proposal_summary(proposal: dict[str, Any]) -> str:
    """Plain-text fallback for notifications."""
    kind = KIND_LABELS.get(proposal["kind"], proposal["kind"])
    subject = proposal.get("question") or (proposal.get("current") or {}).get(
        "question"
    )
    return f"Knowledge base proposal to {kind}: {esc(clip(subject or '', 150))}"


def proposal_blocks(
    proposal: dict[str, Any], *, review_buttons: bool, withdraw_button: bool = False
) -> list[dict]:
    """The proposal as a message: what's proposed, against what's there now,
    and the outcome once it's handled."""
    kind = proposal["kind"]
    current = proposal.get("current") or {}
    blocks = [
        _section(
            f":rac_info: {proposer_ref(proposal)} proposes to "
            f"*{KIND_LABELS.get(kind, kind)}* in `{esc(proposal['space'])}`"
            + (
                " from an answered question"
                if proposal.get("origin") == "conversation"
                else ""
            )
        )
    ]

    if kind == "create":
        blocks.append(_section(f"*Question*\n{quote(proposal.get('question'))}"))
        blocks.append(_section(f"*Answer*\n{quote(proposal.get('answer'), 1500)}"))
    elif kind == "update":
        for field, label in (("question", "Question"), ("answer", "Answer")):
            new = proposal.get(field)
            if new is not None and new != current.get(field):
                blocks.append(
                    _section(
                        f"*{label} now*\n{quote(current.get(field))}\n"
                        f"*{label} proposed*\n{quote(new, 1500)}"
                    )
                )
        if not any(proposal.get(f) is not None for f in ("question", "answer")):
            blocks.append(_section(f"*Entry*\n{quote(current.get('question'))}"))
    else:
        blocks.append(
            _section(
                f"*Entry*\n{quote(current.get('question'))}\n{quote(current.get('answer'))}"
            )
        )

    details = []
    visibility = proposal.get("visibility")
    if visibility and visibility != current.get("visibility"):
        details.append(
            "visible to helpers only" if visibility == "internal" else "public"
        )
    if proposal.get("url") and proposal.get("url") != current.get("url"):
        details.append(f"link: {esc(proposal['url'])}")
    if proposal.get("entry_id"):
        details.append(f"entry ID {proposal['entry_id']}")
    if link := reference_link(proposal):
        details.append(link)
    details.append(f"proposal ID {proposal['id']}")
    blocks.append(_context(" · ".join(details)))
    if proposal.get("note"):
        blocks.append(_section(f"*Note from the proposer*\n{quote(proposal['note'])}"))

    status = str(proposal.get("status") or "pending")
    if status != "pending":
        line = STATUS_LINES.get(status) or status
        if status != "withdrawn" and proposal.get("reviewed_by"):
            line += f" by {person_ref(proposal['reviewed_by'])}"
        if proposal.get("review_note"):
            line += f"\n{quote(proposal['review_note'])}"
        blocks.append(_section(line))
        if status == "approved" and kind != "archive":
            value = proposal_value(proposal)
            blocks.append(
                {
                    "type": "actions",
                    "elements": [
                        _button(":pencil2: Edit", "kb-entry-edit", value),
                        _button(":wastebasket: Delete", "kb-entry-delete", value),
                    ],
                }
            )
        return blocks

    value = proposal_value(proposal)
    buttons = []
    if review_buttons:
        buttons += [
            _button(":white_check_mark: Approve", "kb-approve", value, "primary"),
            _button(":pencil2: Edit and approve", "kb-edit", value),
            _button(":x: Reject", "kb-reject", value, "danger"),
        ]
    if withdraw_button:
        buttons.append(
            _button(":leftwards_arrow_with_hook: Withdraw", "kb-withdraw", value)
        )
    if buttons:
        blocks.append({"type": "actions", "elements": buttons})
    return blocks


# --- modals -----------------------------------------------------------------


def _modal(title: str, blocks: list[dict], **extra: Any) -> dict:
    view = {
        "type": "modal",
        "title": {"type": "plain_text", "text": clip(title, 24)},
        "close": {"type": "plain_text", "text": "Close"},
        "blocks": blocks,
    }
    if "submit" in extra:
        extra["submit"] = {"type": "plain_text", "text": extra["submit"]}
    view.update(extra)
    return view


def message_modal(title: str, text: str) -> dict:
    return _modal(title, [_section(text)])


def _option(text: str, value: str) -> dict:
    return {"text": {"type": "plain_text", "text": clip(text, 75)}, "value": value}


def _space_select(spaces: list[str], default: str | None) -> dict:
    element: dict[str, Any] = {
        "type": "static_select",
        "action_id": "space",
        "options": [_option(s, s) for s in spaces],
    }
    if default in spaces:
        element["initial_option"] = _option(default or "", default or "")
    return {
        "type": "input",
        "block_id": "space",
        "label": {"type": "plain_text", "text": "Space"},
        "element": element,
    }


def _text_input(
    block_id: str,
    label: str,
    *,
    initial: str | None = None,
    multiline: bool = False,
    optional: bool = False,
    max_length: int = 3000,
    hint: str | None = None,
) -> dict:
    element: dict[str, Any]
    if block_id in ("question", "answer", "note"):
        # Rich text, so "#channel" and "@person" can be picked while typing
        element = {"type": "rich_text_input", "action_id": block_id}
        if initial:
            element["initial_value"] = mrkdwn_to_rich_text(initial)
    else:
        element = {
            "type": "plain_text_input",
            "action_id": block_id,
            "multiline": multiline,
            "max_length": max_length,
        }
        if initial:
            element["initial_value"] = clip(initial, max_length)
    block: dict[str, Any] = {
        "type": "input",
        "block_id": block_id,
        "optional": optional,
        "label": {"type": "plain_text", "text": label},
        "element": element,
    }
    if hint:
        block["hint"] = {"type": "plain_text", "text": hint}
    return block


def _visibility_input(initial: str = "public") -> dict:
    options = [
        _option("Public: bots may show it to anyone asking", "public"),
        _option("Internal: only helpers see it", "internal"),
    ]
    return {
        "type": "input",
        "block_id": "visibility",
        "label": {"type": "plain_text", "text": "Who can see it"},
        "element": {
            "type": "radio_buttons",
            "action_id": "visibility",
            "options": options,
            "initial_option": options[0] if initial != "internal" else options[1],
        },
    }


def entry_fields(
    *,
    question: str | None = None,
    answer: str | None = None,
    url: str | None = None,
    visibility: str = "public",
) -> list[dict]:
    return [
        _text_input("question", "Question", initial=question, max_length=1000),
        _text_input("answer", "Answer", initial=answer, multiline=True),
        _text_input(
            "url",
            "Link",
            initial=url,
            optional=True,
            max_length=2000,
            hint="Where to read more, if anywhere",
        ),
        _visibility_input(visibility),
    ]


def propose_modal(
    spaces: list[str],
    default_space: str | None,
    *,
    kind: str = "create",
    entry: dict[str, Any] | None = None,
    question: str | None = None,
    answer: str | None = None,
) -> dict:
    """For a new entry, or to change or remove an existing one (entry given)."""
    metadata = {"kind": kind}
    blocks: list[dict] = []
    if entry:
        metadata |= {"entry_id": entry["id"], "space": entry["space"]}
        blocks.append(_context(f"Entry ID {entry['id']} in `{esc(entry['space'])}`"))
    else:
        blocks.append(_space_select(spaces, default_space))
    if kind == "archive":
        blocks.append(
            _section(f"*Remove this entry?*\n{quote((entry or {}).get('question'))}")
        )
    else:
        blocks += entry_fields(
            question=(entry or {}).get("question", question),
            answer=(entry or {}).get("answer", answer),
            url=(entry or {}).get("url"),
            visibility=(entry or {}).get("visibility", "public"),
        )
    blocks.append(
        _text_input(
            "note",
            "Note for the reviewer",
            optional=True,
            multiline=True,
            max_length=2000,
        )
    )
    titles = {
        "create": "Propose an entry",
        "update": "Suggest a change",
        "archive": "Suggest removing",
    }
    return _modal(
        titles[kind],
        blocks,
        callback_id="kb-propose",
        submit="Send for review",
        private_metadata=json.dumps(metadata),
    )


def entry_modal(entry: dict[str, Any], value: str, *, delete: bool) -> dict:
    """Reviewers change or remove an approved entry without another review."""
    if delete:
        blocks = [_section(f"*Delete this entry?*\n{quote(entry['question'])}")]
    else:
        blocks = entry_fields(
            question=entry["question"],
            answer=entry["answer"],
            url=entry.get("url"),
            visibility=entry.get("visibility") or "public",
        )
    blocks.append(_context(f"Entry ID {entry['id']} in `{esc(entry['space'])}`"))
    return _modal(
        "Delete entry" if delete else "Edit entry",
        blocks,
        callback_id="kb-entry-delete-confirm" if delete else "kb-entry-save",
        submit="Delete" if delete else "Save",
        private_metadata=value,
    )


def edit_approve_modal(proposal: dict[str, Any]) -> dict:
    current = proposal.get("current") or {}

    def pick(field: str) -> Any:
        value = proposal.get(field)
        return value if value is not None else current.get(field)

    blocks = [
        _context(
            f"Proposal ID {proposal['id']} from {person_ref(proposal.get('proposed_by'))} "
            f"in `{esc(proposal['space'])}`. Your changes are saved when you approve."
        ),
        *entry_fields(
            question=pick("question"),
            answer=pick("answer"),
            url=pick("url"),
            visibility=pick("visibility") or "public",
        ),
        _text_input(
            "note",
            "Note to the proposer",
            optional=True,
            multiline=True,
            max_length=2000,
        ),
    ]
    return _modal(
        "Edit and approve",
        blocks,
        callback_id="kb-edit-approve",
        submit="Approve",
        private_metadata=proposal_value(proposal),
    )


def reject_modal(proposal: dict[str, Any]) -> dict:
    return _modal(
        "Reject proposal",
        [
            _section(esc(proposal_summary(proposal))),
            _text_input(
                "note",
                "Why? (sent to the proposer)",
                optional=True,
                multiline=True,
                max_length=2000,
            ),
        ],
        callback_id="kb-reject-confirm",
        submit="Reject",
        private_metadata=proposal_value(proposal),
    )


def search_modal(
    spaces: list[str],
    default_space: str | None,
    *,
    query: str | None = None,
    results: list[dict] | None = None,
    can_propose: bool = False,
) -> dict:
    blocks = [
        _space_select(spaces, default_space),
        _text_input("query", "Search for", initial=query, max_length=500),
    ]
    if results is not None:
        blocks.append({"type": "divider"})
        if not results:
            blocks.append(_section("Nothing found. Try other words?"))
        for result in results:
            tags = []
            if result.get("visibility") == "internal":
                tags.append("helpers only")
            if result.get("origin") == "doc":
                tags.append(f"from {esc(result.get('source') or 'a document')}")
            if result.get("similarity") is not None:
                tags.append(f"{round(result['similarity'] * 100)}% match")
            link = f"\n<{esc(result['url'])}|Read more>" if result.get("url") else ""
            section = _section(
                f"*{esc(clip(result['question'], 300))}*\n"
                f"{quote(result['answer'], 600)}{link}"
            )
            if can_propose and result.get("origin") != "doc":
                section["accessory"] = {
                    "type": "overflow",
                    "action_id": "kb-suggest",
                    "options": [
                        _option(
                            "Suggest a change",
                            f"update:{result['space']}:{result['id']}",
                        ),
                        _option(
                            "Suggest removing",
                            f"archive:{result['space']}:{result['id']}",
                        ),
                    ],
                }
            blocks.append(section)
            if tags:
                blocks.append(_context(" · ".join(tags)))
    return _modal(
        "Search knowledge",
        blocks,
        callback_id="kb-search",
        submit="Search",
    )


def backfill_modal() -> dict:
    options = [
        _option(f"Last {n} resolved tickets", str(n)) for n in (50, 100, 250, 500)
    ]
    options.append(_option("All resolved tickets", "all"))
    return _modal(
        "Backfill",
        [
            _section(
                "Reads past resolved tickets and proposes the reusable answers. "
                "They wait for review in the Knowledge tab instead of being posted "
                "to the approval channel. You'll get a DM when it's done."
            ),
            {
                "type": "input",
                "block_id": "limit",
                "label": {"type": "plain_text", "text": "How far back"},
                "element": {
                    "type": "static_select",
                    "action_id": "limit",
                    "options": options,
                    "initial_option": options[0],
                },
            },
        ],
        callback_id="kb-backfill",
        submit="Start",
    )


def members_modal(spaces: list[str], default_space: str | None) -> dict:
    roles = [
        _option("Helper: can see everything, propose and approve", "helper"),
        _option("Admin: can also edit entries and manage members", "admin"),
        _option("No access", "none"),
    ]
    return _modal(
        "Manage access",
        [
            _space_select(spaces, default_space),
            {
                "type": "input",
                "block_id": "users",
                "label": {"type": "plain_text", "text": "People"},
                "element": {"type": "multi_users_select", "action_id": "users"},
            },
            {
                "type": "input",
                "block_id": "role",
                "label": {"type": "plain_text", "text": "Role"},
                "element": {
                    "type": "static_select",
                    "action_id": "role",
                    "options": roles,
                    "initial_option": roles[0],
                },
            },
        ],
        callback_id="kb-members",
        submit="Save",
    )


# --- reading modal submissions ----------------------------------------------


def form_value(values: dict[str, Any], block_id: str) -> Any:
    """The value of an input in a submitted view, whatever kind it is."""
    element = (values.get(block_id) or {}).get(block_id) or {}
    if "rich_text_value" in element:
        return rich_value(element["rich_text_value"])
    if "selected_option" in element:
        option = element["selected_option"]
        return option["value"] if option else None
    if "selected_users" in element:
        return element["selected_users"] or []
    value = element.get("value")
    return value.strip() if isinstance(value, str) and value.strip() else None
