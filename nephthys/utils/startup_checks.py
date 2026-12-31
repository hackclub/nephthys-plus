import logging

from openai import AuthenticationError
from openai import PermissionDeniedError
from slack_sdk.errors import SlackApiError

from nephthys.utils import ai
from nephthys.utils.env import env

# auth.test errors that mean the token itself is bad. Anything else (rate limits,
# Slack being down) is no reason to stop the bot from starting
BAD_TOKEN_ERRORS = {
    "account_inactive",
    "invalid_auth",
    "not_authed",
    "token_expired",
    "token_revoked",
}


async def run_startup_checks():
    """Reports misconfiguration at startup, instead of the first time the bot
    needs something.

    Only a Slack token that Slack rejects stops startup. Everything else is
    logged, so a deployment which currently works keeps working.
    """
    bot_user_id = await check_token("SLACK_BOT_TOKEN", env.slack_bot_token)
    user_id = None
    # Optional. auth.test with no token would check the bot token a second time
    if env.slack_user_token:
        user_id = await check_token("SLACK_USER_TOKEN", env.slack_user_token)
    if user_id:
        await check_delete_access()
    await check_channels(bot_user_id, user_id)
    await check_ai_api_key()


async def check_token(name: str, token: str) -> str | None:
    """The user ID the token belongs to, or None if Slack couldn't be asked."""
    try:
        identity = await env.slack_client.auth_test(token=token)
    except SlackApiError as e:
        error = e.response.get("error")
        if error in BAD_TOKEN_ERRORS:
            raise RuntimeError(f"{name} was rejected by Slack: {error}") from e
        logging.warning(f"Couldn't check {name}: {error}")
        return None
    except Exception:
        logging.warning(f"Couldn't check {name}", exc_info=True)
        return None
    return identity.get("user_id")


async def check_delete_access():
    # Prometheus can delete messages without an admin token
    if env.prometheus_api_key:
        return
    try:
        if not await env.workspace_admin_available():
            logging.warning(
                "SLACK_USER_TOKEN isn't a workspace admin's and PROMETHEUS_API_KEY isn't set, so Nephthys can't delete other people's messages"
            )
    except Exception:
        logging.warning(
            "Couldn't check whether SLACK_USER_TOKEN is a workspace admin's",
            exc_info=True,
        )


async def get_channel_ids(user_id: str) -> set[str]:
    """The channels a user is in, as far as the bot token can see them."""
    channel_ids: set[str] = set()
    cursor = None
    while True:
        response = await env.slack_client.users_conversations(
            user=user_id,
            types="public_channel,private_channel",
            exclude_archived=True,
            limit=999,
            cursor=cursor,
        )
        channel_ids.update(channel["id"] for channel in response.get("channels", []))
        cursor = response.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            return channel_ids


async def check_channels(bot_user_id: str | None, user_id: str | None):
    """Checks the memberships listed in docs/deployment.md."""
    if not bot_user_id:
        return
    try:
        bot_channels = await get_channel_ids(bot_user_id)
        user_channels = await get_channel_ids(user_id) if user_id else None
    except Exception:
        logging.warning("Couldn't check channel membership", exc_info=True)
        return

    for name, channel_id in (
        ("SLACK_HELP_CHANNEL", env.slack_help_channel),
        ("SLACK_BTS_CHANNEL", env.slack_bts_channel),
        ("SLACK_TICKET_CHANNEL", env.slack_ticket_channel),
        ("SLACK_HEARTBEAT_CHANNEL", env.slack_heartbeat_channel),
    ):
        if channel_id and channel_id not in bot_channels:
            logging.error(
                f"The bot isn't in {name} ({channel_id}). Invite it, or check the channel ID"
            )

    # The user token's account only has to be in the ticket channel. If the bot
    # isn't in it either, a private channel is hidden from this lookup
    ticket_channel = env.slack_ticket_channel
    if (
        user_channels is not None
        and ticket_channel in bot_channels
        and ticket_channel not in user_channels
    ):
        logging.error(
            f"The account behind SLACK_USER_TOKEN ({user_id}) isn't in SLACK_TICKET_CHANNEL ({ticket_channel}). Add it to the channel"
        )


async def check_ai_api_key():
    if not ai.ai_client:
        return
    # Hack Club AI and OpenRouter serve /models without a key, so it would
    # accept any key there
    if ai.base_url == ai.DEFAULT_BASE_URL:
        path = "/stats"
    elif "openrouter.ai" in ai.base_url:
        path = "/key"
    else:
        path = "/models"
    try:
        client = ai.ai_client.with_options(timeout=10, max_retries=0)
        await client.get(path, cast_to=object)
    except (AuthenticationError, PermissionDeniedError) as e:
        logging.error(f"The AI provider rejected AI_API_KEY: {e}")
    except Exception:
        logging.warning("Couldn't check AI_API_KEY", exc_info=True)
