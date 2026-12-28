import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from typing import overload

from aiohttp import ClientSession
from dotenv import load_dotenv
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from starlette.datastructures import Secret

from nephthys.transcripts import transcripts
from nephthys.transcripts.transcript import Transcript

# Static paths
STATIC_DIR = Path(Path.cwd() / "nephthys" / "public")
TEMPLATES_DIR = Path(Path.cwd() / "nephthys" / "templates")

load_dotenv(override=True)


@overload
def get_environ[T: str](key: str, default: T) -> str | T: ...
@overload
def get_environ(key: str, default: None = None) -> str | None: ...
def get_environ(key: str, default: str | None = None) -> str | None:
    return os.environ.get(key, default)


def get_environ_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name, None)
    if value is None:
        return default
    value = value.strip().lower()
    if value in {"1", "true", "t", "yes", "y", "on"}:
        return True
    if value in {"0", "false", "f", "no", "n", "off"}:
        return False
    raise ValueError(f"Invalid boolean env var {name}={value!r}")


@dataclass
class HCAConfig:
    client_id: str
    client_secret: str
    base_url: str
    session_secret: Secret


def create_hca_config(environment: str) -> HCAConfig | None:
    hca_client_id = os.environ.get("HCA_CLIENT_ID")
    hca_client_secret = os.environ.get("HCA_CLIENT_SECRET")
    session_secret = os.environ.get("SESSION_SECRET")
    if (not hca_client_id) and (not hca_client_secret):
        return None
    if (not hca_client_id) or (not hca_client_secret):
        raise ValueError(
            "Both of HCA_CLIENT_ID and HCA_CLIENT_SECRET must be set; or neither must be set (for no HCA integration)"
        )
    if not session_secret:
        if environment != "development":
            raise ValueError(
                "SESSION_SECRET environment variable must be set when HCA integration is enabled"
            )
        logging.info(
            "Generating random session signing secret for development (set SESSION_SECRET to persist sessions)"
        )
        session_secret = secrets.token_urlsafe(32)

    return HCAConfig(
        client_id=hca_client_id,
        client_secret=hca_client_secret,
        base_url=os.environ.get("HCA_BASE_URL", "https://auth.hackclub.com"),
        session_secret=Secret(session_secret),
    )


def get_base_url() -> str:
    if base_url := os.environ.get("BASE_URL"):
        return base_url.rstrip("/")
    if coolify_url := os.environ.get("COOLIFY_URL"):
        logging.info(f"Using base URL from Coolify: base_url={coolify_url}")
        return coolify_url.rstrip("/")
    # Falling back to this means that it'll use assets served by nephthys.hackclub.com, which does work
    FALLBACK_URL = "https://nephthys.hackclub.com"
    logging.warning(f"Using fallback base_url={FALLBACK_URL}")
    return FALLBACK_URL.rstrip("/")


class Environment:
    def __init__(self):
        self.slack_bot_token = os.environ.get("SLACK_BOT_TOKEN", "unset")
        self.slack_user_token = os.environ.get("SLACK_USER_TOKEN") or None
        self.slack_signing_secret = os.environ.get("SLACK_SIGNING_SECRET", "unset")
        self.slack_app_token = os.environ.get("SLACK_APP_TOKEN")

        self.flaron_url = os.environ.get(
            "FLARON_URL", "https://flaron.halceon.dev"
        ).rstrip("/")
        self.uptime_url = os.environ.get("UPTIME_URL")
        self.prometheus_api_key = os.environ.get("PROMETHEUS_API_KEY")
        # Keys are per channel, so the ticket channel needs its own
        self.prometheus_ticket_api_key = os.environ.get("PROMETHEUS_TICKET_API_KEY")
        self.prometheus_base_url = os.environ.get(
            "PROMETHEUS_BASE_URL", "https://prometheus.hackclub.com"
        ).rstrip("/")
        self.slack_client_id = os.environ.get("HELPER_OAUTH_CLIENT_ID")
        self.slack_client_secret = os.environ.get("HELPER_OAUTH_CLIENT_SECRET")
        self.token_encryption_key = os.environ.get("TOKEN_ENCRYPTION_KEY")
        self.helper_oauth = bool(
            self.slack_client_id
            and self.slack_client_secret
            and self.token_encryption_key
        )
        self.ai_title_model = os.environ.get(
            "AI_TITLE_MODEL", "anthropic/claude-haiku-5.5"
        )
        self.ai_category_model = os.environ.get("AI_CATEGORY_MODEL", "jev-latest")
        self.ai_credit_model = os.environ.get("AI_CREDIT_MODEL", "jev-latest")
        self.ai_stale_model = os.environ.get("AI_STALE_MODEL", "jev-latest")
        self.decision_backend = os.environ.get("DECISION_BACKEND", "jev").lower()
        self.ai_help_model = os.environ.get(
            "AI_HELP_MODEL", "anthropic/claude-haiku-5.5"
        )
        # Nephthys Sharp, the optional upgrade, adds the knowledge base. Off by
        # default, so a deployment is plain Nephthys Plus until it opts in
        self.sharp = get_environ_bool("SHARP", default=False)
        # In Sharp the "ask ai" button is off unless set: the knowledge base
        # replaces it
        self.ai_help_min_tickets = int(
            os.environ.get("AI_HELP_MIN_TICKETS", "-1" if self.sharp else "4")
        )
        # Set to false to stop AI from picking category tags for new tickets
        self.ai_category_tagging = get_environ_bool("AI_CATEGORY_TAGGING", default=True)
        self.ai_faq_model = os.environ.get("AI_FAQ_MODEL", self.ai_category_model)
        # Only link an FAQ entry when the model is at least this confident
        self.ai_faq_min_confidence = float(
            os.environ.get("AI_FAQ_MIN_CONFIDENCE", "0.6")
        )

        self.otel_logs_url = os.environ.get("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT")
        self.otel_service_name = os.environ.get("OTEL_SERVICE_NAME", "nephthys")
        # Allows easily providing HTTP Basic Auth credentials formatted as user:pass
        self.otel_logs_basic_auth = os.environ.get("OTEL_EXPORTER_OTLP_LOGS_BASIC_AUTH")

        self.environment = os.environ.get("ENVIRONMENT", "development")
        default_log_level = (
            logging.WARNING if self.environment == "production" else logging.INFO
        )
        self.log_level_stderr = (
            os.environ.get("LOG_LEVEL_STDERR")
            or os.environ.get("LOG_LEVEL")
            or default_log_level
        )
        self.log_level_otel = os.environ.get("LOG_LEVEL_OTEL", logging.INFO)
        self.base_url: str = get_base_url()

        self.slack_help_channel = os.environ.get("SLACK_HELP_CHANNEL", "unset")
        self.slack_ticket_channel = os.environ.get("SLACK_TICKET_CHANNEL")
        self.slack_bts_channel = os.environ.get("SLACK_BTS_CHANNEL", "unset")
        # Where knowledge base proposals are posted for approval
        self.slack_kb_channel = (
            os.environ.get("SLACK_KB_CHANNEL") or self.slack_bts_channel
        )
        self.slack_maintainer_id = os.environ.get("SLACK_MAINTAINER_ID", "unset")
        self.feedback_channel_id = os.environ.get("FEEDBACK_CHANNEL_ID")
        self.program = os.environ.get("PROGRAM", "summer_of_making")
        self.daily_summary = get_environ_bool("DAILY_SUMMARY", default=True)
        self.daily_summary_max_tickets = int(
            os.environ.get("DAILY_SUMMARY_MAX_TICKETS", 50)
        )
        self.credit_non_helpers = get_environ_bool("CREDIT_NON_HELPERS", default=True)
        # Remove Slackbot auto-responses from the help channel. Needs the same
        # delete access as ?deleteop (Prometheus key or workspace admin token)
        self.delete_slackbot_responses = get_environ_bool(
            "DELETE_SLACKBOT_RESPONSES", default=True
        )
        # How many distinct helpers (the proposer counts as one) must approve a
        # change to the channel anchor before it goes live.
        self.anchor_approvals_required = max(
            1, int(os.environ.get("ANCHOR_APPROVALS_REQUIRED", "3"))
        )
        # How many days a pending anchor change waits for approvals before it is
        # discarded. Set to 0 to never expire.
        self.anchor_proposal_expiry_days = max(
            0, int(os.environ.get("ANCHOR_PROPOSAL_EXPIRY_DAYS", "21"))
        )
        # Explicit channel name -> ID overrides for anchor links, as "name:ID,name:ID".
        # Used when the bot can't list channels (e.g. Enterprise Grid restrictions).
        self.anchor_channel_ids = {
            name.strip().lstrip("#"): channel_id.strip()
            for name, _, channel_id in (
                pair.partition(":")
                for pair in os.environ.get("ANCHOR_CHANNEL_IDS", "").split(",")
                if pair.strip()
            )
            if name.strip() and channel_id.strip()
        }
        self.enable_feedback = get_environ_bool("ENABLE_FEEDBACK", default=False)
        self.app_title = os.environ.get("APP_TITLE", "helper heidi")
        self.hca = create_hca_config(self.environment)

        self.port = int(os.environ.get("PORT", 3000))

        # The knowledge base service (knowledge/). With SHARP on, both must be set
        # (KB_URL is filled in below when it runs embedded) for the Knowledge
        # tab, the BTS review messages and the message shortcut.
        self.kb_url = (os.environ.get("KB_URL") or "").rstrip("/") or None
        # Sharp without KB_URL runs the knowledge base inside this app: served
        # at /knowledge for other clients, called in-process by Nephthys
        self.kb_embedded = self.sharp and not self.kb_url
        if self.kb_embedded:
            self.kb_url = "http://knowledge"
        self.kb_api_key = os.environ.get("KB_API_KEY") or None
        # The space new proposals go to by default, e.g. summer-of-making
        self.kb_space = os.environ.get("KB_SPACE") or None
        # Turn resolved tickets into proposals for admins to review. Needs the
        # ingest grant on the space, and an AI key
        self.kb_distill = get_environ_bool("KB_DISTILL", default=True)
        self.kb_suggest = get_environ_bool("KB_SUGGEST", default=True)
        self.ai_distill_model = os.environ.get(
            "AI_DISTILL_MODEL", "anthropic/claude-haiku-5.5"
        )

        self.slack_heartbeat_channel = os.environ.get("SLACK_HEARTBEAT_CHANNEL")
        # Warnings and errors posted to the heartbeat channel are collected for
        # this long and posted together
        self.slack_log_flush_seconds = float(
            os.environ.get("SLACK_LOG_FLUSH_SECONDS", "60")
        )
        # After an error is posted, its repeats are only counted for this long
        self.slack_log_cooldown_seconds = float(
            os.environ.get("SLACK_LOG_COOLDOWN_SECONDS", "1800")
        )
        # How many times one kind of error pings the maintainer per reset
        # window. 0 means no limit
        self.slack_log_max_pings = max(
            0, int(os.environ.get("SLACK_LOG_MAX_PINGS", "3"))
        )
        # An error's ping count starts over this long after its first ping.
        # 0 means it only starts over when the bot restarts
        self.slack_log_ping_reset_seconds = max(
            0.0, float(os.environ.get("SLACK_LOG_PING_RESET_SECONDS", "86400"))
        )
        # Post "N more since last time" when a cooldown ends with held repeats
        self.slack_log_summary = get_environ_bool("SLACK_LOG_SUMMARY", default=True)

        # Stale ticket auto-close: number of days of inactivity before closing
        # Set to a positive integer to enable, leave unset to disable
        stale_days_str = os.environ.get("STALE_TICKET_DAYS")
        if stale_days_str:
            try:
                stale_days = int(stale_days_str)
                self.stale_ticket_days = stale_days if stale_days > 0 else None
                if stale_days <= 0:
                    logging.warning(
                        f"STALE_TICKET_DAYS must be positive, got {stale_days}. Disabling."
                    )
            except ValueError:
                logging.warning(
                    f"Invalid STALE_TICKET_DAYS value: {stale_days_str}. Disabling."
                )
                self.stale_ticket_days = None
        else:
            self.stale_ticket_days = None

        unset = [key for key, value in self.__dict__.items() if value == "unset"]

        if unset:
            raise ValueError(f"Missing environment variables: {', '.join(unset)}")

        self.session: ClientSession
        matching_transcript = next(
            (
                inst
                for program_cls in transcripts
                if (inst := program_cls()).program_snake_case
                == self.program.lower().replace(" ", "_")
            ),
            None,
        )

        if matching_transcript:
            self.transcript = matching_transcript
        else:
            transcript_kwargs = {
                "program_name": self.program,
                "help_channel": self.slack_help_channel,
                "ticket_channel": self.slack_ticket_channel or "",
                "team_channel": self.slack_bts_channel,
                "program_owner": self.slack_maintainer_id,
            }
            for field in (
                "faq_link",
                "faq_canvas_id",
                "faq_events_question",
                "faq_suggestion",
                "event_channel_suggestion",
                "slack_id_auto_reply",
                "first_ticket_create",
                "ticket_create",
                "wait_time_estimate",
                "resolve_ticket_button",
                "ticket_resolve",
                "ticket_resolve_stale",
                "ticket_reopen",
                "thread_broadcast_delete",
                "ticket_feedback_text",
            ):
                if value := os.environ.get(field.upper()):
                    transcript_kwargs[field] = value.replace("\\n", "\n")
            self.transcript = Transcript(**transcript_kwargs)

        self.slack_client = AsyncWebClient(token=self.slack_bot_token)
        # Filled in at startup; until then no message metadata is trusted
        self.slack_app_id: str | None = None

        # Cache whether the user token has workspace admin privileges
        self._workspace_admin_available: bool | Literal["unchecked"] = "unchecked"

    async def workspace_admin_available(self) -> bool:
        """Check if the provided user token has workspace admin privileges."""
        if self._workspace_admin_available != "unchecked":
            return self._workspace_admin_available
        if not self.slack_user_token:
            # auth_test(token=None) would silently check the bot token instead
            self._workspace_admin_available = False
            return False
        try:
            user_token_identity = await self.slack_client.auth_test(
                token=self.slack_user_token
            )
        except SlackApiError as e:
            # A revoked token, or one whose owner was deactivated, would otherwise
            # raise on every check. Run as if it wasn't set until a restart
            logging.error(
                f"SLACK_USER_TOKEN no longer works ({e.response.get('error')}), "
                "so workspace admin features are disabled. Remove or replace it."
            )
            self._workspace_admin_available = False
            return False
        user_id = user_token_identity.get("user_id")
        if not user_id:
            # e.g. an app-level (xapp-) token was given instead of a user token
            logging.error(
                f"SLACK_USER_TOKEN doesn't belong to a user, so workspace admin features are disabled: {user_token_identity}"
            )
            self._workspace_admin_available = False
            return False
        user_info_response = await self.slack_client.users_info(user=user_id)
        user_info = user_info_response["user"]
        if not user_info:
            raise ValueError("Failed to get user info from Slack API.")
        self._workspace_admin_available = user_info["is_admin"]
        return user_info["is_admin"]


env = Environment()
