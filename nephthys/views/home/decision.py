from nephthys.database.tables import User
from nephthys.utils.decision_backend import get_decision_backend
from nephthys.utils.decision_backend import my_vote
from nephthys.utils.decision_backend import vote_counts
from nephthys.views.home import AppHomeView
from nephthys.views.home.anchor import get_anchor_blocks
from nephthys.views.home.components.header import get_header

DESCRIPTIONS = {
    "local": "self-hosted classifiers and plain rules (no external model)",
    "jev": "Jev decides categories, team tags, FAQ matches, credit and stale closing",
}


def _button(backend: str, mine: str | None) -> dict:
    selected = mine == backend
    button = {
        "type": "button",
        "text": {
            "type": "plain_text",
            "text": f"{'Voted: ' if selected else 'Vote '}{backend}",
            "emoji": True,
        },
        "action_id": f"decision-vote-{backend}",
        "value": backend,
    }
    if selected:
        button["style"] = "primary"
    return button


async def get_decision_view(user: User | None) -> dict:
    header = get_header(user, AppHomeView.DECISIONS)
    can_vote = bool(user and (user.helper or user.admin))
    active = await get_decision_backend()
    counts = await vote_counts()
    mine = await my_vote(user.slack_id) if user and can_vote else None

    lines = "\n".join(
        f"• `{b}`: *{counts.get(b, 0)}* vote{'s' if counts.get(b, 0) != 1 else ''}"
        f", {DESCRIPTIONS[b]}"
        for b in ("local", "jev")
    )
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": ":ballot_box_with_ballot: Decision backend",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"active right now: *`{active}`*\n{lines}\n\n"
                "the backend with the most helper votes wins. a tie or no votes keeps the default.",
            },
        },
    ]
    if can_vote:
        blocks.append(
            {
                "type": "actions",
                "elements": [_button("local", mine), _button("jev", mine)],
            }
        )
    else:
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": ":rac_thumbs: only helpers can vote"}
                ],
            }
        )
    blocks.append({"type": "divider"})
    blocks.extend(await get_anchor_blocks(user))
    return {"type": "home", "blocks": [*header, *blocks]}
