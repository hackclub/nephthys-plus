from datetime import datetime
from datetime import UTC

from blockkit import Actions
from blockkit import Button
from blockkit import Divider
from blockkit import Header
from blockkit import Home
from blockkit import Section
from blockkit.core import ModalBlock

from nephthys.database.tables import AiResponse
from nephthys.database.tables import User
from nephthys.views.home import AppHomeView
from nephthys.views.home.components.error_screen import error_screen
from nephthys.views.home.components.header import get_header_components

REPORTED = "reported"
ALL = "all"
FILTERS = (REPORTED, ALL)
PER_PAGE = 15
MAX_MODAL_TEXT = 2900

HINTS = {
    REPORTED: "when a helper runs `?wrong` on a bad AI answer, the report shows up here",
    ALL: "every AI answer saved since this feature was installed, reported or not",
}


def message_link(record: AiResponse) -> str:
    return (
        f"https://hackclub.slack.com/archives/{record.channel_id}"
        f"/p{record.message_ts.replace('.', '')}"
    )


def _ago(ts: datetime | None) -> str:
    if ts is None:
        return ""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    unix = int(ts.timestamp())
    return f"<!date^{unix}^{{ago}}|{ts:%Y-%m-%d %H:%M %Z}>"


def _where(filt: str):
    return AiResponse.rejected_at.is_not_null() if filt == REPORTED else None


def _clip(text: str, limit: int) -> str:
    return text[:limit] + "…" if len(text) > limit else text


def _record_blocks(record: AiResponse) -> list[ModalBlock]:
    if record.rejected_at:
        title = _clip(record.reason or "No reason given", 200)
        meta = f"reported by <@{record.rejected_by}> {_ago(record.rejected_at)}"
    else:
        title = "Not reported"
        meta = f"saved {_ago(record.created_at)}"
    meta += f" · model `{record.model}` · {record.program}"
    question = _clip(record.question or "", 140)
    blocks: list[ModalBlock] = [
        Section(
            text=f"*{title}*\n_{meta}_\n{question}",
            accessory=Button(
                text=":mag: view",
                action_id="ai-feedback-view",
                value=str(record.id),
            ),
        ),
        Actions(
            [
                Button(
                    text=":link: open in Slack",
                    action_id=f"ai-feedback-open-{record.id}",
                    url=message_link(record),
                    value=str(record.id),
                )
            ]
        ),
        Divider(),
    ]
    return blocks


def _plain(text: str) -> dict:
    return {"type": "plain_text", "text": text, "emoji": False}


def _truncated(text: str) -> str:
    if len(text) <= MAX_MODAL_TEXT:
        return text
    return text[:MAX_MODAL_TEXT] + "\n\n_(truncated)…"


def get_ai_feedback_modal(record: AiResponse) -> dict:
    feedback = [f"*model:* `{record.model}`", f"*program:* {record.program}"]
    if record.rejected_at:
        feedback.append(
            f"*reported by:* <@{record.rejected_by}> {_ago(record.rejected_at)}"
        )
    if record.reason:
        feedback.append(f"*reason:* {_clip(record.reason, 500)}")
    if record.removed_at:
        feedback.append(f"*removed:* {_ago(record.removed_at)}")
    else:
        feedback.append("*removed:* still posted in the thread")

    return {
        "type": "modal",
        "title": {"type": "plain_text", "text": f"AI answer #{record.id}"},
        "close": {"type": "plain_text", "text": "Close"},
        "blocks": [
            {
                "type": "section",
                "text": _plain(f"Question\n\n{_truncated(record.question or '')}"),
            },
            {
                "type": "section",
                "text": _plain(f"AI answer\n\n{_truncated(record.response or '')}"),
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "\n".join(feedback),
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"<{message_link(record)}|open the answer in Slack>",
                },
            },
        ],
    }


async def get_ai_feedback_view(
    user: User | None, filt: str = REPORTED, page: int = 1
) -> dict:
    header = get_header_components(user, AppHomeView.AI_FEEDBACK)
    if not user or not (user.helper or user.admin):
        return error_screen(
            header,
            ":rac_info: helpers only",
            "only helpers and admins can review AI answer feedback.",
        )
    if filt not in FILTERS:
        filt = REPORTED

    where = _where(filt)
    count_query = AiResponse.count()
    if where is not None:
        count_query = count_query.where(where)
    total = await count_query
    if total == 0:
        title = (
            ":rac_cute: no reported answers yet"
            if filt == REPORTED
            else ":rac_cute: no saved AI answers yet"
        )
        return Home(
            [
                *header,
                Header(title),
                Section(HINTS[filt]),
            ]
        ).build()

    total_pages = (total + PER_PAGE - 1) // PER_PAGE
    page = max(1, min(page, total_pages))
    order_by = AiResponse.rejected_at if filt == REPORTED else AiResponse.created_at
    select_query = AiResponse.objects()
    if where is not None:
        select_query = select_query.where(where)
    records = (
        await select_query.order_by(order_by, ascending=False)
        .limit(PER_PAGE)
        .offset((page - 1) * PER_PAGE)
    )

    label = "reported wrong" if filt == REPORTED else "saved AI answers"
    blocks: list[ModalBlock] = [
        Header(f":rac_thumbsdown: {total} {label}"),
        Section(HINTS[filt]),
        Actions(
            [
                Button(
                    text="Reported",
                    action_id=f"ai-feedback-filter-{REPORTED}",
                    style=Button.PRIMARY if filt == REPORTED else None,
                ),
                Button(
                    text="All answers",
                    action_id=f"ai-feedback-filter-{ALL}",
                    style=Button.PRIMARY if filt == ALL else None,
                ),
            ]
        ),
        Divider(),
    ]
    for record in records:
        blocks.extend(_record_blocks(record))

    if total_pages > 1:
        nav = Actions()
        for p in range(1, total_pages + 1):
            nav.add_element(
                Button(
                    text=f"Page {p}",
                    action_id=f"ai-feedback-page-{filt}-{p}",
                    style=Button.PRIMARY if p == page else None,
                )
            )
        blocks.append(nav)

    return Home([*header, *blocks]).build()
