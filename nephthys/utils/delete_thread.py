import asyncio
import logging

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.utils.env import env

client = AsyncWebClient(token=env.slack_bot_token)

delete_queue = asyncio.Queue()


async def process_queue():
    """
    Continuously processes messages from the delete_queue.
    Retrieves a message (channel_id, message_ts) and attempts to delete it using Slack API.
    Prefers the user token when present; the bot fallback can only delete its own messages.
    Handles rate limiting by retrying after the specified delay.
    Logs errors for other Slack API failures.
    """
    while True:
        channel_id, message_ts = await delete_queue.get()
        try:
            await client.chat_delete(
                channel=channel_id,
                ts=message_ts,
                as_user=True,
                token=env.slack_user_token or env.slack_bot_token,
            )
            logging.info(
                f"Successfully deleted message {message_ts} in channel {channel_id}."
            )
        except SlackApiError as e:
            if e.response and e.response["error"] == "ratelimited":
                retry_after = int(e.response.headers.get("Retry-After", 1))
                await asyncio.sleep(retry_after)
                await delete_queue.put((channel_id, message_ts))
            elif e.response and e.response["error"] == "message_not_found":
                logging.info(
                    f"Message {message_ts} in channel {channel_id} not found. It might have been already deleted."
                )
            elif (
                not env.slack_user_token
                and e.response
                and e.response["error"] in ("cant_delete_message", "no_permission")
            ):
                logging.error(
                    f"Cannot delete message {message_ts} in channel {channel_id}: "
                    "SLACK_USER_TOKEN is not configured and the bot token can only "
                    "delete its own messages. Additional bot scopes do not allow "
                    "deleting other people's messages."
                )
            else:
                logging.error(
                    f"Failed to delete message in channel {channel_id} with ts {message_ts}: {e.response['error']}"
                )
        except Exception as e:
            logging.error(
                f"An unexpected error occurred while processing delete queue for message {message_ts} in channel {channel_id}: {e}",
                exc_info=True,
            )
            await delete_queue.put((channel_id, message_ts))
        finally:
            delete_queue.task_done()

        await asyncio.sleep(0.5)


async def add_message_to_delete_queue(channel_id: str, message_ts: str):
    """
    Adds a message identifier (channel_id, message_ts) to the asynchronous delete queue.
    """
    if not channel_id or not message_ts:
        logging.error(
            "Attempted to add invalid message to delete queue: channel_id or message_ts is missing."
        )
        return
    await delete_queue.put((channel_id, message_ts))
    logging.info(f"Added message {message_ts} in channel {channel_id} to delete queue.")


async def add_thread_to_delete_queue(channel_id: str, thread_ts: str):
    """
    Adds a thread identifier (channel_id, thread_ts) to the asynchronous delete queue.
    This is used to delete entire threads in Slack.
    """
    if not channel_id or not thread_ts:
        logging.error(
            "Attempted to add invalid thread to delete queue: channel_id or thread_ts is missing."
        )
        return
    await delete_queue.put((channel_id, thread_ts))
    messages = await client.conversations_replies(
        channel=channel_id,
        ts=thread_ts,
        token=env.slack_user_token or env.slack_bot_token,
    )
    msgs = messages.get("messages", [])
    if not msgs:
        return
    for message in msgs:
        if "ts" in message:
            await delete_queue.put((channel_id, message["ts"]))

    logging.info(f"Added thread {thread_ts} in channel {channel_id} to delete queue.")
