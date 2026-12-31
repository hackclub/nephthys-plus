import logging
from datetime import datetime
from datetime import UTC
from typing import Any

from httpx import HTTPStatusError
from openai import OpenAIError
from openai.types.chat import ChatCompletion
from prometheus_client import Counter
from prometheus_client import Histogram
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.actions.ask_ai import ask_ai_on_mention
from nephthys.actions.resolve import resolve
from nephthys.database.enums import TicketStatus
from nephthys.database.enums import UserType
from nephthys.database.tables import BotMessage
from nephthys.database.tables import CategoryTag
from nephthys.database.tables import TeamTag
from nephthys.database.tables import Ticket
from nephthys.database.tables import User
from nephthys.events.message.send_backend_message import backend_message_blocks
from nephthys.events.message.send_backend_message import backend_message_fallback_text
from nephthys.events.message.send_backend_message import send_backend_message
from nephthys.macros import run_macro
from nephthys.utils import prometheus
from nephthys.utils.ai import ai_available
from nephthys.utils.ai import ai_client
from nephthys.utils.ai import decisions
from nephthys.utils.ai import provider_routing
from nephthys.utils.attachments import attachment_parts
from nephthys.utils.auto_reply import matches_slack_id_question
from nephthys.utils.decision_backend import get_decision_backend
from nephthys.utils.env import env
from nephthys.utils.faq import event_suggestion
from nephthys.utils.faq import faq_suggestion_text
from nephthys.utils.faq import match_faq
from nephthys.utils.flaron import is_not_identity_verified
from nephthys.utils.local_category import local_category_name
from nephthys.utils.performance import perf_timer
from nephthys.utils.promote import maybe_promote
from nephthys.utils.slack_user import get_user_profile
from nephthys.utils.stats import average_wait_minutes
from nephthys.utils.stats import format_wait
from nephthys.utils.ticket_methods import delete_and_clean_up_ticket
from nephthys.utils.ticket_methods import reply_to_ticket
from nephthys.utils.ticket_methods import ThreadGoneError
from nephthys.utils.title import clean_title

# Message subtypes that should be handled by on_message (messages with no subtype are always handled)
ALLOWED_SUBTYPES = ["file_share", "me_message", "thread_broadcast"]

# Macros that can run in threads started by Slackbot, Slack or other bots
NO_TICKET_MACROS = {"threadrip", "deleteop"}
BOT_USER_IDS = {"USLACKBOT", "SLACK"}
BOT_SUBTYPES = {"slackbot_response", "bot_message"}
# Slack ID questions are closed with this user credited
SLACK_ID_AUTO_REPLY_CREDIT = "U09KKMHLS15"

TICKET_TITLE_GENERATION_DURATION = Histogram(
    "nephthys_ticket_title_generation_duration_seconds",
    "How long it takes to generate a ticket title using AI",
)


FAQ_MATCH_DURATION = Histogram(
    "nephthys_faq_match_duration_seconds",
    "How long it takes to match a ticket to an FAQ entry using AI",
)


TICKET_CATEGORY_GENERATION_DURATION = Histogram(
    "nephthys_ticket_category_generation_duration_seconds",
    "How long it takes to generate a category tag using AI",
)


AI_TOKENS = Counter(
    "nephthys_ai_tokens_total",
    "Number of tokens used for AI requests",
    ["task", "type", "model"],
)


async def handle_message_sent_to_channel(event: dict[str, Any], client: AsyncWebClient):
    """Tell a non-helper off because they sent a thread message with the 'send to channel' box checked."""
    await prometheus.delete_message(
        ts=event["ts"],
        channel=event["channel"],
        reason="Non-helper broadcast a thread reply to the channel",
    )
    await client.chat_postEphemeral(
        channel=event["channel"],
        user=event["user"],
        text=env.transcript.thread_broadcast_delete,
        thread_ts=event["thread_ts"] if "thread_ts" in event else event["ts"],
    )


async def is_bot_thread(channel: str, thread_ts: str) -> bool:
    """Whether the thread's parent message was sent by Slackbot, Slack or a bot."""
    try:
        res = await env.slack_client.conversations_replies(
            channel=channel, ts=thread_ts, limit=1
        )
    except SlackApiError:
        logging.warning(f"Couldn't fetch thread parent thread_ts={thread_ts}")
        return False
    messages = res.get("messages") or []
    if not messages:
        return False
    parent = messages[0]
    return bool(
        parent.get("bot_id")
        or parent.get("user") in BOT_USER_IDS
        or parent.get("subtype") in BOT_SUBTYPES
    )


async def handle_message_in_thread(event: dict[str, Any], db_user: User | None):
    """Handle a message sent in a help thread.

    - If the message starts with "?" (and is from a helper), run the corresponding macro.
    - Otherwise, update the assigned helper, ticket status, and lastMsg fields.
    """
    ticket_message = (
        await Ticket.objects(Ticket.opened_by)
        .where(Ticket.msg_ts == event["thread_ts"])
        .first()
    )
    if not ticket_message and db_user and db_user.helper:
        first = event.get("text", "").split(maxsplit=1)
        name = (
            first[0].lstrip("?").lower() if first and first[0].startswith("?") else ""
        )
        if name in NO_TICKET_MACROS and await is_bot_thread(
            event["channel"], event["thread_ts"]
        ):
            # Threads started by Slackbot, Slack, other bots, etc. never get a
            # ticket, but helpers still need to be able to delete them.
            await run_macro(
                name=name,
                ticket=Ticket(
                    msg_ts=event["thread_ts"],
                    status=TicketStatus.CLOSED,
                    opened_by=None,
                ),
                helper=db_user,
                text=event["text"],
                macro_ts=event["ts"],
            )
            return
    if not ticket_message:
        if db_user and db_user.helper and event.get("text", "").startswith("?"):
            logging.warning(
                f"Macro sent in thread without a ticket thread_ts={event['thread_ts']} helper_id={db_user.id}"
            )
            await env.slack_client.chat_postEphemeral(
                channel=event["channel"],
                thread_ts=event["thread_ts"],
                user=event["user"],
                text="No ticket exists for this thread, so macros can't run here.",
            )
        return
    text: str = event.get("text", "")
    first_word = text.split()[0].lower() if text.strip() else ""

    is_author = bool(
        ticket_message.opened_by and event["user"] == ticket_message.opened_by.slack_id
    )
    if (
        not is_author
        and not event.get("bot_id")
        and not ticket_message.first_reply_at
        and ticket_message.status != TicketStatus.CLOSED
    ):
        await Ticket.update({Ticket.first_reply_at: datetime.now(UTC)}).where(
            Ticket.msg_ts == event["thread_ts"]
        )

    if db_user and db_user.helper and first_word.startswith("?"):
        await run_macro(
            name=first_word.lstrip("?"),
            ticket=ticket_message,
            helper=db_user,
            text=text,
            macro_ts=event["ts"],
        )
        return

    # Update lastMsg fields in DB
    is_helper = bool(db_user and db_user.helper)
    await Ticket.update(
        {
            Ticket.last_msg_at: datetime.now(),
            Ticket.last_msg_by: (
                UserType.AUTHOR
                if is_author
                else UserType.HELPER
                if is_helper
                else UserType.OTHER
            ),
        }
    ).where(Ticket.msg_ts == event["thread_ts"])

    # Ensure the ticket is assigned to the helper who last sent a message
    if db_user and db_user.helper and ticket_message.status != TicketStatus.CLOSED:
        logging.info(
            f"Assigning ticket ticket_id={ticket_message.id} to helper user_id={db_user.id}"
        )
        await Ticket.update(
            {
                Ticket.assigned_to: db_user.id,
                Ticket.status: TicketStatus.IN_PROGRESS,
                Ticket.assigned_at: (
                    datetime.now()
                    if not ticket_message.assigned_at
                    else ticket_message.assigned_at
                ),
            }
        ).where(Ticket.msg_ts == event["thread_ts"])

    if is_author:
        await ask_ai_on_mention(event, ticket_message, env.slack_client)


async def handle_new_question(
    event: dict[str, Any], client: AsyncWebClient, db_user: User | None
):
    """Handle a new support question posted in the help channel.

    Creates a ticket in the database, sends a message in the support thread
    and in the tickets channel, and generates an AI-powered ticket title.

    Args:
        event (Dict[str, Any]): The Slack event containing the new question.
        client (AsyncWebClient): Slack API client.
        db_user (User | None): The database user object, or None if user doesn't exist yet.
    """
    author_id = event.get("user", "unknown")
    text = event.get("text", "")
    async with perf_timer("Slack user info fetch"):
        author = await get_user_profile(author_id)

    if db_user:
        async with perf_timer("Getting ticket count from DB"):
            past_tickets = await Ticket.count().where(Ticket.opened_by == db_user.id)
        db_user_id = db_user.id
    else:
        past_tickets = 0
        username = author.username()
        async with perf_timer("Creating user in DB"):
            updated_records = (
                await User.insert(User(slack_id=author_id, username=username))
                .on_conflict(
                    target=User.slack_id,
                    action="DO UPDATE",
                    values=[User.username],
                )
                .returning(User.id)
            )
            if not updated_records or not updated_records[0].get("id"):
                raise ValueError(
                    f"Failed to upsert user in DB for slack_id={author_id}"
                )
            db_user_id = updated_records[0]["id"]

    async with perf_timer("Sending backend ticket message"):
        ticket_message = await send_backend_message(
            author_user_id=author_id,
            description=text,
            msg_ts=event["ts"],
            past_tickets=past_tickets,
            client=client,
            display_name=author.display_name(),
            profile_pic=author.profile_pic_512x() or "",
        )

    ticket_message_ts = ticket_message["ts"] if ticket_message else event["ts"]
    if not ticket_message_ts:
        logging.error(f"Ticket message has no ts: {ticket_message}")
        return

    user_facing_message_text = (
        env.transcript.first_ticket_create.replace("(user)", author.display_name())
        if past_tickets == 0
        else env.transcript.ticket_create.replace("(user)", author.display_name())
    )
    ticket_url = (
        f"https://hackclub.slack.com/archives/{env.slack_ticket_channel}/p{ticket_message_ts.replace('.', '')}"
        if ticket_message
        else ""
    )

    wait_estimate = None
    if env.transcript.wait_time_estimate:
        try:
            async with perf_timer("Calculating average wait time"):
                average_wait = await average_wait_minutes()
            if average_wait is not None:
                wait_estimate = env.transcript.wait_time_estimate.replace(
                    "{wait}", format_wait(average_wait)
                )
        except Exception:
            logging.error("Failed to calculate the average wait time", exc_info=True)

    try:
        async with perf_timer("Sending user-facing FAQ message"):
            user_facing_message = await send_user_facing_message(
                event,
                client,
                text=user_facing_message_text,
                ticket_url=ticket_url,
                show_ask_ai=0 <= env.ai_help_min_tickets <= past_tickets
                and await ai_available(),
                wait_estimate=wait_estimate,
            )
    except ThreadGoneError:
        logging.warning(
            f"Cancelling ticket-creation actions because thread appears to be gone thread_ts={event['ts']}"
        )
        return

    user_facing_message_ts = user_facing_message["ts"]
    if not user_facing_message_ts:
        logging.error(f"User-facing message has no ts: {user_facing_message}")
        return

    async with perf_timer("Creating ticket in DB"):
        ticket = Ticket(
            description=text,
            status=TicketStatus.OPEN,
            msg_ts=event["ts"],
            ticket_ts=ticket_message_ts,
            opened_by=db_user_id,
            assigned_at=None,
            closed_at=None,
            reopened_at=None,
        )
        await ticket.save()

        bot_msg = BotMessage(
            channel_id=event["channel"],
            ts=user_facing_message_ts,
            ticket=ticket.id,
        )
        await bot_msg.save()

    async with perf_timer(
        "AI ticket title generation", TICKET_TITLE_GENERATION_DURATION
    ):
        title = await generate_ticket_title(text, event.get("files"))

    async with perf_timer(
        "AI category tag generation", TICKET_CATEGORY_GENERATION_DURATION
    ):
        category_tag = await generate_category_tag(text)

    ticket.title = title
    if category_tag:
        ticket.category_tag = category_tag
    await ticket.save()

    team_tag = await generate_team_tag(text)
    if team_tag:
        await ticket.add_m2m(team_tag, m2m=Ticket.team_tags)

    if ticket_message and env.slack_ticket_channel and (category_tag or team_tag):
        blocks = await backend_message_blocks(
            author_user_id=author_id,
            msg_ts=event["ts"],
            past_tickets=past_tickets,
            current_category_tag_id=category_tag.id if category_tag else None,
            current_team_tag_ids=[team_tag.id] if team_tag else None,
        )

        await client.chat_update(
            channel=env.slack_ticket_channel,
            ts=ticket_message_ts,
            text=backend_message_fallback_text(author_id, text),
            blocks=blocks,
        )

    try:
        await client.reactions_add(
            channel=event["channel"], name="thinking_face", timestamp=event["ts"]
        )
    except SlackApiError as e:
        if e.response.get("error") != "message_not_found":
            raise e
        # This means the parent message has been deleted while we've been processing it
        # therefore we should unsend the bot messages and remove the ticket from the DB
        logging.warning(
            f"Top-level message for thread_ts={event['ts']} has been deleted. Cleaning up and deleting ticket_id={ticket.id}"
        )
        await delete_and_clean_up_ticket(ticket)
        return

    if env.transcript.slack_id_auto_reply and matches_slack_id_question(text):
        try:
            await reply_to_ticket(
                ticket=ticket,
                client=client,
                text=env.transcript.slack_id_auto_reply.replace("{user_id}", author_id),
            )
            await resolve(
                ts=ticket.msg_ts,
                resolver=SLACK_ID_AUTO_REPLY_CREDIT,
                client=client,
                send_resolved_message=False,
                credit_to=SLACK_ID_AUTO_REPLY_CREDIT,
            )
        except (SlackApiError, ThreadGoneError) as e:
            logging.warning(f"Failed to send Slack ID auto reply: {e}")

    async with perf_timer("IDV status lookup"):
        not_verified = await is_not_identity_verified(author_id)

    async with perf_timer("AI FAQ matching", FAQ_MATCH_DURATION):
        faq_match = await match_faq(text, not_identity_verified=not_verified)

    suggestion = None
    if faq_match.entry:
        suggestion = faq_suggestion_text(faq_match.entry)
    elif faq_match.event:
        suggestion = event_suggestion(faq_match.event)
    if suggestion:
        try:
            await reply_to_ticket(
                ticket=ticket,
                client=client,
                text=suggestion,
                # Turns "#channel" in a knowledge base answer into a link
                link_names=bool(faq_match.entry and faq_match.entry.from_kb),
                ai_model=(
                    env.ai_faq_model
                    if await get_decision_backend() == "jev"
                    else "local-faq"
                ),
            )
            await Ticket.update({Ticket.ai_reply_at: datetime.now(UTC)}).where(
                (Ticket.msg_ts == ticket.msg_ts) & Ticket.ai_reply_at.is_null()
            )
        except (SlackApiError, ThreadGoneError) as e:
            logging.warning(f"Failed to send FAQ suggestion message: {e}")


async def send_user_facing_message(
    event: dict[str, Any],
    client: AsyncWebClient,
    text: str,
    ticket_url: str,
    show_ask_ai: bool = False,
    wait_estimate: str | None = None,
):
    """Send a user-facing message in the question thread with the provided text
    and a resolve button.

    Args:
        event: The Slack event containing the original message.
        client: Slack API client.
        text: The message text to display to the user.
        ticket_url: URL to the backend ticket.
        show_ask_ai: Whether to add the "BETA ask ai" button.
        wait_estimate: Small context line under the buttons with the typical wait.

    Returns:
        The Slack API response containing the posted message.
    """
    buttons: list[dict[str, Any]] = [
        {
            "type": "button",
            "text": {
                "type": "plain_text",
                "text": env.transcript.resolve_ticket_button,
            },
            "style": "primary",
            "action_id": "mark_resolved",
            "value": f"{event['ts']}",
        },
    ]
    if show_ask_ai:
        buttons.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "BETA ask ai"},
                "action_id": "ask_ai",
                "value": f"{event['ts']}",
            }
        )
    blocks: list[dict[str, Any]] = [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": text},
        },
        {"type": "actions", "elements": buttons},
    ]
    if wait_estimate:
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": wait_estimate}],
            }
        )
    response = await client.chat_postMessage(
        channel=event["channel"],
        text=text,
        blocks=blocks,
        thread_ts=event.get("ts"),
        unfurl_links=False,
        unfurl_media=False,
    )
    msg: dict = response["message"]  # type: ignore (assuming it exists)
    msg_ts = msg.get("ts")
    if not msg_ts:
        raise ValueError(f"User-facing message has no ts: {msg}")
    if not msg.get("thread_ts"):
        logging.warning(
            f"User-facing message was sent outside of thread. Attempted to send to thread_ts={event['ts']}. Unsending."
        )
        await client.chat_delete(channel=event["channel"], ts=msg_ts)
        raise ThreadGoneError()
    return msg


def metadata_payload(event: dict[str, Any], event_type: str) -> dict | None:
    source = event if event.get("metadata") else event.get("message")
    if not isinstance(source, dict):
        return None
    # Any Slack app can attach metadata, so only trust what our own app posted
    app_id = source.get("app_id") or (source.get("bot_profile") or {}).get("app_id")
    if not env.slack_app_id or app_id != env.slack_app_id:
        return None
    metadata = source.get("metadata")
    if not isinstance(metadata, dict):
        return None
    if metadata.get("event_type") != event_type:
        return None
    payload = metadata.get("event_payload")
    return payload if isinstance(payload, dict) else None


def get_forwarded_ticket_user(event: dict[str, Any]) -> str | None:
    payload = metadata_payload(event, "nephthys_plus_forward")
    if not payload or payload.get("ticket") is not True:
        return None
    source_user_id = payload.get("source_user_id")
    return source_user_id if isinstance(source_user_id, str) else None


def get_web_reply_user(event: dict[str, Any]) -> str | None:
    """The ticket author a website reply was sent for (see api/web_tickets.py)"""
    payload = metadata_payload(event, "nephthys_plus_web_reply")
    source_user_id = (payload or {}).get("source_user_id")
    return source_user_id if isinstance(source_user_id, str) else None


async def delete_slackbot_response(event: dict[str, Any]) -> None:
    """Remove a top-level Slackbot auto-response from the help channel.

    Custom Slackbot responses fire on keywords in people's questions and clutter
    the channel. The bot token can't delete Slackbot's messages, so this goes
    through the same path as ?deleteop.
    """
    if not env.delete_slackbot_responses:
        return
    if event.get("channel") != env.slack_help_channel:
        return
    if event.get("thread_ts") and event["thread_ts"] != event.get("ts"):
        # Only top-level responses; leave replies in threads alone
        return
    if not await prometheus.can_delete_others():
        return
    ts = event["ts"]
    if await prometheus.delete_message(
        ts=ts,
        channel=event["channel"],
        reason="Slackbot auto-response in the help channel",
    ):
        logging.info(f"Deleted Slackbot auto-response ts={ts}")


async def on_message(event: dict[str, Any], client: AsyncWebClient):
    """
    Handle incoming messages in Slack.
    """
    forwarded_user_id = get_forwarded_ticket_user(event)
    if forwarded_user_id:
        if await Ticket.objects().where(Ticket.msg_ts == event["ts"]).first():
            return
        forwarded_event = {**event, "user": forwarded_user_id}
        db_user = await User.objects().where(User.slack_id == forwarded_user_id).first()
        await handle_new_question(forwarded_event, client, db_user)
        return

    web_reply_user_id = get_web_reply_user(event)
    if web_reply_user_id:
        event = {**event, "user": web_reply_user_id}

    if event.get("subtype") == "slackbot_response":
        await delete_slackbot_response(event)
        return
    if "subtype" in event and event["subtype"] not in ALLOWED_SUBTYPES:
        return
    if "bot_id" in event and not (event.get("user") and event.get("thread_ts")):
        logging.info(f"Ignoring bot message from {event['bot_id']}")
        return

    maybe_promote(event)

    async with perf_timer("DB user lookup"):
        db_user = (
            await User.objects()
            .where(User.slack_id == event.get("user", "unknown"))
            .first()
        )

    # Messages sent in a thread with the "send to channel" checkbox checked
    if event.get("subtype") == "thread_broadcast" and not (db_user and db_user.helper):
        async with perf_timer("Handling message sent to channel"):
            await handle_message_sent_to_channel(event, client)

    if event.get("thread_ts"):
        await handle_message_in_thread(event, db_user)
        return

    await handle_new_question(event, client, db_user)

    if env.uptime_url and env.environment == "production":
        async with env.session.get(env.uptime_url) as res:
            if res.status != 200:
                logging.error(
                    f"Failed to ping uptime URL: {res.status} - {await res.text()}"
                )
            else:
                logging.info(
                    f"Successfully pinged uptime URL: {res.status} - {await res.text()}"
                )


async def generate_ticket_title(
    text: str, files: list[dict[str, Any]] | None = None
) -> str | None:
    if not ai_client:
        return None

    prompt = f"Here is a message from a user: {text or '(no text)'}\n\nPlease give this ticket a title."
    file_parts = await attachment_parts(files or [])
    user_content: str | list[Any] = (
        [{"type": "text", "text": prompt}, *file_parts] if file_parts else prompt
    )

    model = env.ai_title_model
    try:
        response: ChatCompletion = await ai_client.chat.completions.create(
            model=model,
            reasoning_effort="low",
            extra_body=provider_routing(model),
            max_completion_tokens=5000,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a helpful assistant that helps organise tickets for Hack Club's support team. You're going to take in a message and give it a title. "
                        "The title will be used for internal dashboards, short ticket lists, and other similar places. "
                        "You will return no other content. Use proper sentence case, not title case. Avoid quote marks."
                        "Even if it's silly please summarise it. You can see attached images, PDFs and text files, but not other kinds of file. "
                        "Use no more than 7 words, but as few as possible. "
                        "Some internal terms you should spell/capitalise correctly: Hack Club, Hackatime, Stardance. "
                        "Also correctly capitalise terms like VSCode, PyCharm, API, and GitHub."
                    ),
                },
                {
                    "role": "user",
                    "content": user_content,
                },
            ],
        )
    except OpenAIError as e:
        logging.error(f"Failed to get AI response for ticket creation: {e}")
        return None

    if not (len(response.choices) and response.choices[0].message.content):
        logging.error(f"AI title generation is missing content: {response}")
        return None

    # Track token usage
    input = response.usage.prompt_tokens if response.usage else None
    output = response.usage.completion_tokens if response.usage else None
    if input and output:
        AI_TOKENS.labels(task="ticket_title", type="input", model=model).inc(input)
        AI_TOKENS.labels(task="ticket_title", type="output", model=model).inc(output)

    title = clean_title(response.choices[0].message.content)
    if not title:
        return None
    # Capitalise first letter
    title = title[0].upper() + title[1:] if len(title) > 1 else title.upper()
    return title


async def generate_category_tag(text: str) -> CategoryTag | None:
    if not env.ai_category_tagging:
        return None
    category_tags = await CategoryTag.objects()
    if not category_tags:
        return None
    if await get_decision_backend() != "jev":
        local_name = await local_category_name(
            text, [tag.name for tag in category_tags]
        )
        if not local_name:
            return None
        return next((tag for tag in category_tags if tag.name == local_name), None)
    if not ai_client:
        return None
    model = env.ai_category_model

    try:
        response = await decisions(
            model=model,
            state={
                "ticket": {
                    "message_content": text,
                }
            },
            questions={
                "category": {
                    "type": "choice",
                    "instructions": "Which internal tracking category should this ticket be labeled as?",
                    "criteria": {tag.name: tag.description for tag in category_tags},
                }
            },
        )
    except HTTPStatusError as e:
        logging.error(
            f'Failed to categorise ticket text="{text}" error="{e}" response="{e.response.text}"'
        )
        return None
    except Exception as e:
        logging.error(
            f'Failed to categorise ticket text="{text}" error="{e}"', exc_info=True
        )
        return None

    category_answer = response["answers"].get("category")
    if not category_answer or category_answer["type"] != "choice":
        logging.error(
            f'AI response is missing category answer for text="{text}" response="{response}"'
        )
        return None
    chosen_category = category_answer["choice"]
    category_tag = next(
        (tag for tag in category_tags if tag.name == chosen_category), None
    )
    if not category_tag:
        logging.error(f'AI chose invalid category tag name: "{chosen_category}"')
        return None

    tokens = response.get("usage", {}).get("input_tokens")
    if tokens:
        AI_TOKENS.labels(task="category_tag", type="input", model=model).inc(tokens)
    logging.info(
        f"Successfully generated category tag category={category_tag.slug} confidence={category_answer.get('confidence', '?')} tokens={tokens}"
    )

    return category_tag


async def generate_team_tag(text: str) -> TeamTag | None:
    if not env.ai_category_tagging or await get_decision_backend() != "jev":
        return None
    team_tags = await TeamTag.objects()
    if not team_tags or not ai_client:
        return None
    model = env.ai_category_model

    try:
        response = await decisions(
            model=model,
            state={"ticket": {"message_content": text}},
            questions={
                "team_tag": {
                    "type": "choice",
                    "instructions": "Which team tag best fits this ticket? If a general or catch-all tag is available, choose it when no specialized team fits; otherwise choose the best-matching team.",
                    "criteria": {tag.name: None for tag in team_tags},
                }
            },
        )
    except HTTPStatusError as e:
        logging.error(
            f'Failed to choose team tag for ticket text="{text}" error="{e}" response="{e.response.text}"'
        )
        return None
    except Exception as e:
        logging.error(
            f'Failed to choose team tag for ticket text="{text}" error="{e}"',
            exc_info=True,
        )
        return None

    answer = response["answers"].get("team_tag")
    if not answer or answer["type"] != "choice":
        logging.error(
            f'AI response is missing team tag answer for text="{text}" response="{response}"'
        )
        return None

    team_tag = next((tag for tag in team_tags if tag.name == answer["choice"]), None)
    if not team_tag:
        logging.error(f'AI chose invalid team tag name: "{answer["choice"]}"')
        return None

    tokens = response.get("usage", {}).get("input_tokens")
    if tokens:
        AI_TOKENS.labels(task="team_tag", type="input", model=model).inc(tokens)
    logging.info(
        f"Successfully generated team tag tag={team_tag.name} confidence={answer.get('confidence', '?')} tokens={tokens}"
    )
    return team_tag
