import asyncio
import contextlib
import logging
from datetime import datetime

import matplotlib
import uvicorn
from aiohttp import ClientSession
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from starlette.applications import Starlette

from nephthys.tasks.close_stale import close_stale_tickets
from nephthys.tasks.daily_stats import send_daily_stats
from nephthys.tasks.update_helpers import update_helpers
from nephthys.utils.anchor import ensure_latest as ensure_anchor_latest
from nephthys.utils.delete_thread import process_queue
from nephthys.utils.env import env
from nephthys.utils.faq import refresh_faq_entries
from nephthys.utils.knowledge import enabled as kb_enabled
from nephthys.utils.knowledge import ensure_webhook as ensure_kb_webhook
from nephthys.utils.knowledge import sync_helpers as sync_kb_helpers
from nephthys.utils.logging import parse_level_name
from nephthys.utils.logging import send_heartbeat
from nephthys.utils.logging import setup_otel_logging
from nephthys.utils.logging import SlackHandler
from nephthys.utils.nps import update_nps_anchor
from nephthys.utils.slack import app as slack_app
from nephthys.utils.startup_checks import run_startup_checks
from piccolo_conf import DB

load_dotenv()

try:
    import uvloop

    asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
except ImportError:
    pass

logging.basicConfig(level=logging.NOTSET)
logging.root.setLevel(logging.NOTSET)
stderr_logger = logging.StreamHandler()
stderr_logger.setLevel(parse_level_name(env.log_level_stderr))
stderr_logger.setFormatter(logging.Formatter(logging.BASIC_FORMAT))
logging.getLogger().handlers = [stderr_logger, SlackHandler()]
if env.otel_logs_url:
    setup_otel_logging()

# Prevent matplotlib from trying to open a window when generating graphs
matplotlib.use("agg")


def _kb_lifespan():
    # Starlette skips a mounted app's lifespan, so the embedded knowledge
    # base's pool, embedding and webhook deliveries start here
    if not env.kb_embedded:
        return contextlib.nullcontext()
    from knowledge.api import app as kb_app

    return kb_app.router.lifespan_context(kb_app)


@contextlib.asynccontextmanager
async def main(_app: Starlette):
    # Before the heartbeat, which fails if the bot can't post to that channel
    await run_startup_checks()
    await send_heartbeat(":heidi-wave: Bot is online!")

    async with ClientSession() as session, _kb_lifespan():
        env.session = session
        await DB.start_connection_pool()
        me = await env.slack_client.auth_test()
        bot_info = await env.slack_client.bots_info(bot=me["bot_id"])
        bot = bot_info["bot"]
        if not bot:
            raise ValueError("Slack didn't say which app the bot token belongs to")
        env.slack_app_id = bot["app_id"]

        scheduler = AsyncIOScheduler(timezone="Europe/London")
        if env.daily_summary:
            scheduler.add_job(send_daily_stats, "cron", hour=0, minute=0)

        if env.stale_ticket_days:
            scheduler.add_job(
                close_stale_tickets,
                "interval",
                hours=1,
                max_instances=1,
                next_run_time=datetime.now(),
            )
        else:
            logging.debug("Stale ticket closing has not been configured")
        if env.feedback_channel_id:
            scheduler.add_job(
                update_nps_anchor,
                "interval",
                hours=1,
                max_instances=1,
                next_run_time=datetime.now(),
            )
        if env.transcript.faq_canvas_id:
            scheduler.add_job(
                refresh_faq_entries,
                "interval",
                minutes=15,
                max_instances=1,
            )
        if env.sharp and not kb_enabled():
            logging.warning("SHARP is on, but KB_API_KEY isn't set")
        elif not env.sharp and env.kb_url:
            logging.warning("KB_URL is set but ignored, because SHARP is off")
        if kb_enabled():
            # Picks up spaces Nephthys was given access to since it started
            scheduler.add_job(
                ensure_kb_webhook,
                "interval",
                minutes=30,
                max_instances=1,
                next_run_time=datetime.now(),
            )
            scheduler.add_job(sync_kb_helpers, "interval", minutes=30, max_instances=1)
        scheduler.start()

        delete_msg_task = asyncio.create_task(process_queue())
        await update_helpers()
        await refresh_faq_entries()
        if env.slack_help_channel and env.slack_help_channel != "unset":
            asyncio.create_task(ensure_anchor_latest(env.slack_help_channel))
        handler = None
        if env.slack_app_token:
            if env.environment == "production":
                logging.warning(
                    "You are currently running Socket mode in production. This is NOT RECOMMENDED - you should set up a proper HTTP server with a request URL."
                )

            handler = AsyncSocketModeHandler(slack_app, env.slack_app_token)
            logging.info("Starting Socket Mode handler")
            await handler.connect_async()

        logging.info(f"Starting Uvicorn on port {env.port}")

        yield
        await DB.close_connection_pool()
        scheduler.shutdown()
        delete_msg_task.cancel()

        if handler:
            logging.info("Stopping Socket Mode handler")
            await handler.close_async()


def start():
    uvicorn.run(
        "nephthys.utils.starlette:app",
        host="0.0.0.0",
        port=env.port,
        log_level="info" if env.environment != "production" else "warning",
        reload=env.environment == "development",
    )


if __name__ == "__main__":
    start()
