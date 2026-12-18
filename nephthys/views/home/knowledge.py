import logging

from nephthys.database.tables import User
from nephthys.utils import knowledge as kb
from nephthys.utils.knowledge import KBError
from nephthys.views import knowledge as views
from nephthys.views.home import AppHomeView
from nephthys.views.home.components.header import get_header

MAX_PER_SPACE = 5
# Slack allows 100 blocks in a view; leave room for the header and footer
MAX_BLOCKS = 90


def _section(text: str) -> dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def _heading(text: str) -> dict:
    return {
        "type": "header",
        "text": {"type": "plain_text", "text": text, "emoji": True},
    }


async def get_knowledge_view(slack_id: str, user: User | None) -> dict:
    header = get_header(user, AppHomeView.KNOWLEDGE)
    if not kb.enabled():
        return {
            "type": "home",
            "blocks": [
                *header,
                _section("The knowledge base isn't set up for this bot yet."),
            ],
        }
    try:
        me = await kb.me(slack_id)
    except KBError as e:
        logging.error(f"Knowledge tab: {e}")
        return {
            "type": "home",
            "blocks": [
                *header,
                _section(":rac_nooo: The knowledge base isn't responding right now."),
            ],
        }
    if not me or not me["spaces"]:
        return {
            "type": "home",
            "blocks": [
                *header,
                _heading(":books: Knowledge base"),
                _section(
                    "You don't have access to the knowledge base yet. "
                    "Ask one of its admins to add you."
                ),
            ],
        }

    readable = kb.spaces_with(me, "read")
    proposable = kb.spaces_with(me, "propose")
    reviewable = kb.spaces_with(me, "review")
    manageable = kb.spaces_with(me, "manage")
    roles = ", ".join(
        f"`{views.esc(s['slug'])}` ({s['role'] or 'access'})" for s in me["spaces"]
    )

    blocks: list[dict] = [
        _heading(":books: Knowledge base"),
        _section(
            "Answers bots use to help people, from the FAQ and from what "
            f"helpers add. Your spaces: {roles}"
        ),
    ]
    buttons = []
    if readable:
        buttons.append(
            views._button(":mag: Search", "kb-open-search", "search", "primary")
        )
    if proposable:
        buttons.append(
            views._button(
                ":heavy_plus_sign: Propose an entry", "kb-open-propose", "propose"
            )
        )
    if manageable:
        buttons.append(
            views._button(
                ":busts_in_silhouette: Manage access", "kb-open-members", "members"
            )
        )
    if manageable:
        buttons.append(
            views._button(
                ":rewind: Backfill from past tickets", "kb-open-backfill", "backfill"
            )
        )
    if buttons:
        blocks.append({"type": "actions", "elements": buttons})
    blocks.append(
        _section(
            ":bulb: Tip: use *Add to knowledge base* from any message's ⋮ menu "
            "to turn a good answer into an entry."
        )
    )

    if reviewable:
        blocks.append({"type": "divider"})
        blocks.append(_heading(":inbox_tray: Waiting for review"))
        found = False
        for space in reviewable:
            try:
                pending = await kb.list_proposals(
                    slack_id, space, mine=False, limit=MAX_PER_SPACE + 1
                )
            except KBError as e:
                blocks.append(
                    _section(f"`{space}`: couldn't load proposals ({e.error})")
                )
                continue
            for proposal in pending[:MAX_PER_SPACE]:
                found = True
                blocks += views.proposal_blocks(
                    proposal,
                    review_buttons=True,
                    withdraw_button=kb.slack_id_of(proposal.get("proposed_by"))
                    == slack_id,
                )
                blocks.append({"type": "divider"})
            if len(pending) > MAX_PER_SPACE:
                blocks.append(
                    _section(
                        f"…and more in `{space}`. Handle these first to see the rest."
                    )
                )
        if not found:
            blocks.append(_section("Nothing to review. :sparkles:"))

    mine: list[dict] = []
    for space in proposable:
        try:
            mine += await kb.list_proposals(
                slack_id, space, mine=True, limit=MAX_PER_SPACE
            )
        except KBError:
            continue
    # Reviewers already see their own in the review list
    mine = [p for p in mine if p["space"] not in reviewable]
    if mine:
        blocks.append({"type": "divider"})
        blocks.append(_heading(":hourglass_flowing_sand: Your proposals"))
        for proposal in mine:
            blocks += views.proposal_blocks(
                proposal, review_buttons=False, withdraw_button=True
            )
            blocks.append({"type": "divider"})

    for space in manageable:
        try:
            members = await kb.list_members(slack_id, space)
        except KBError:
            continue
        admins = [m for m in members if m["role"] == "admin"]
        helpers = [m for m in members if m["role"] == "helper"]

        def names(people: list[dict]) -> str:
            refs = [views.person_ref(p) for p in people[:40]]
            more = f" and {len(people) - 40} more" if len(people) > 40 else ""
            return ", ".join(refs) + more if refs else "nobody yet"

        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": views.clip(
                            f"*`{views.esc(space)}`* admins: {names(admins)} · helpers: {names(helpers)}",
                            2900,
                        ),
                    }
                ],
            }
        )

    if len(blocks) > MAX_BLOCKS:
        blocks = blocks[: MAX_BLOCKS - 1] + [_section("…there's more than fits here.")]
    return {"type": "home", "blocks": [*header, *blocks]}
