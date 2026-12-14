import asyncio
import logging
import os
import re
import sys
import threading
import time
from base64 import b64encode
from contextvars import ContextVar
from dataclasses import dataclass
from dataclasses import replace
from os import environ
from os import uname
from uuid import uuid4

from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs import LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource

from nephthys.utils.env import env


async def send_heartbeat(heartbeat: str, messages: list[str] | None = None):
    if env.slack_heartbeat_channel:
        msg = await env.slack_client.chat_postMessage(
            channel=env.slack_heartbeat_channel, text=heartbeat
        )
        if messages:
            for message in messages:
                await env.slack_client.chat_postMessage(
                    channel=env.slack_heartbeat_channel,
                    text=message,
                    thread_ts=msg["ts"],
                )


# Loggers whose records must never be posted to Slack: posting to Slack uses
# these libraries, so a Slack/network failure would otherwise loop.
_SLACK_IGNORED_LOGGERS = ("slack_sdk", "aiohttp", "httpx", "opentelemetry")
_OUT_OF_CREDITS_COOLDOWN_SECONDS = 3600
# Bounds so a flood of distinct messages can't grow memory without limit
_SLACK_MAX_PENDING = 500
_SLACK_MAX_KEYS = 2000
# How many kinds of message one post lists, and how many tracebacks it threads
_SLACK_MAX_GROUPS = 8
_SLACK_MAX_TRACEBACKS = 3
_OUT_OF_CREDITS = re.compile(
    r"\b402\b|insufficient (credits|funds|balance)|out of credits", re.IGNORECASE
)
# Parts of a message that change between otherwise identical errors: hex ids,
# Slack ids and numbers (timestamps, ticket ids, counts)
_NOISE = re.compile(r"\b[0-9a-f]{8,}\b|\b[UCFTWDG][A-Z0-9]{8,}\b|\d+(\.\d+)?")
_in_slack_handler: ContextVar[bool] = ContextVar("in_slack_handler", default=False)

# Logger, message without ids and numbers, exception type, and where it happened
ErrorKey = tuple[str, str | None, str | None, str | None]


def error_key(
    logger_name: str,
    message: str,
    out_of_credits: bool,
    exc_type: str | None = None,
    location: str | None = None,
) -> ErrorKey:
    """What makes two log messages "the same error" for grouping."""
    if out_of_credits:
        return (logger_name, None, None, None)
    return (logger_name, _NOISE.sub("#", message)[:300], exc_type, location)


def _signature(record: logging.LogRecord) -> tuple[str | None, str | None]:
    """The exception type and the place the error came from: the innermost
    frame of the exception's traceback, else the logging call."""
    exc = record.exc_info[1] if record.exc_info else None
    tb = exc.__traceback__ if exc else None
    if exc is None or tb is None:
        return None, f"{os.path.basename(record.pathname)}:{record.lineno}"
    while tb.tb_next is not None:
        tb = tb.tb_next
    location = f"{os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}"
    return type(exc).__name__, location


@dataclass
class _Pending:
    key: ErrorKey
    levelno: int
    levelname: str
    name: str
    message: str
    traceback: str | None


@dataclass
class _Group:
    first: _Pending
    count: int = 1
    traceback: str | None = None
    # Repeats that were held back during the cooldown before this post
    earlier: int = 0


@dataclass
class _Held:
    """A kind of message that was posted, and the repeats held back since."""

    sent_at: float
    cooldown: float
    last: _Pending
    held: int = 0


def _line(p: _Pending, count: int = 1, earlier: int = 0) -> str:
    notes = []
    if count > 1:
        notes.append(f"×{count}")
    if earlier > 0:
        notes.append(f"{earlier} more since last time")
    suffix = f" ({', '.join(notes)})" if notes else ""
    return f"*{p.levelname}* `{p.name}`: {p.message[:500]}{suffix}"


class SlackHandler(logging.Handler):
    """Posts WARNING+ log records to the Slack heartbeat channel, grouped.

    Records are collected for a window and posted as one message. Records from
    the same logger, call site and exception type that differ only in ids or
    numbers count as the same error: within a window they are posted once with
    a count, and after one is posted its repeats are only counted for a
    cooldown, then reported as "N more since last time". Each error pings the
    maintainer at most max_pings times (0 for no limit) per ping_reset_seconds
    (0 for until restart), counted from its first ping. Defaults come from the
    SLACK_LOG_* settings.
    """

    def __init__(
        self,
        level: int = logging.WARNING,
        flush_seconds: float | None = None,
        cooldown_seconds: float | None = None,
        max_pings: int | None = None,
        ping_reset_seconds: float | None = None,
        summary: bool | None = None,
    ):
        super().__init__(level)
        self.flush_seconds = (
            env.slack_log_flush_seconds if flush_seconds is None else flush_seconds
        )
        self.cooldown_seconds = (
            env.slack_log_cooldown_seconds
            if cooldown_seconds is None
            else cooldown_seconds
        )
        self.max_pings = env.slack_log_max_pings if max_pings is None else max_pings
        self.ping_reset_seconds = (
            env.slack_log_ping_reset_seconds
            if ping_reset_seconds is None
            else ping_reset_seconds
        )
        self.summary = env.slack_log_summary if summary is None else summary
        self._pending: list[_Pending] = []
        self._dropped = 0
        self._held: dict[ErrorKey, _Held] = {}
        # How many times each error has pinged the maintainer, and when the
        # first of those pings was
        self._pings: dict[ErrorKey, tuple[int, float]] = {}
        # emit() can run on worker threads; this guards _pending and _dropped
        self._pending_lock = threading.Lock()
        self._flush_handle: asyncio.TimerHandle | None = None
        # A later flush for held-back repeats whose cooldown will run out
        self._expiry_handle: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Task] = set()
        # The main loop, so records logged from worker threads (e.g. model
        # loading in asyncio.to_thread) still reach Slack
        self._loop: asyncio.AbstractEventLoop | None = None

    def emit(self, record: logging.LogRecord):
        if _in_slack_handler.get() or record.name.startswith(_SLACK_IGNORED_LOGGERS):
            return
        message = record.getMessage()
        # Bolt warns about every event we have no listener for
        if record.name.startswith("slack_bolt") and message.startswith(
            "Unhandled request"
        ):
            return
        try:
            loop = asyncio.get_running_loop()
            self._loop = loop
            in_loop = True
        except RuntimeError:
            loop = self._loop
            in_loop = False
            if loop is None or loop.is_closed():
                return  # no loop to post from; stderr/OTEL still have it

        levelno, levelname = record.levelno, record.levelname
        detail = message + (str(record.exc_info[1]) if record.exc_info else "")
        out_of_credits = levelno >= logging.ERROR and bool(
            _OUT_OF_CREDITS.search(detail)
        )
        if out_of_credits:
            levelno, levelname = logging.WARNING, "WARNING"

        traceback = None
        if record.exc_info:
            traceback = logging.Formatter().formatException(record.exc_info)
        exc_type, location = _signature(record)
        pending = _Pending(
            key=error_key(record.name, message, out_of_credits, exc_type, location),
            levelno=levelno,
            levelname=levelname,
            name=record.name,
            message=message,
            traceback=traceback,
        )
        with self._pending_lock:
            if len(self._pending) < _SLACK_MAX_PENDING:
                self._pending.append(pending)
            else:
                self._dropped += 1

        if in_loop:
            self._arm(loop)
        else:
            loop.call_soon_threadsafe(self._arm, loop)

    def _arm(self, loop: asyncio.AbstractEventLoop):
        """Schedules a flush unless one is already waiting. Runs on the loop."""
        if self._flush_handle is None:
            self._flush_handle = loop.call_later(
                self.flush_seconds, self._start_flush, loop
            )

    def _start_flush(self, loop: asyncio.AbstractEventLoop, expiry: bool = False):
        if expiry:
            self._expiry_handle = None
        else:
            self._flush_handle = None
        task = loop.create_task(self._flush(loop))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _cooldown_for(self, key: ErrorKey) -> float:
        if key[1] is None:
            return max(self.cooldown_seconds, _OUT_OF_CREDITS_COOLDOWN_SECONDS)
        return self.cooldown_seconds

    def _collect(self, now: float) -> tuple[list[_Group], list[_Held], int]:
        """Groups the pending records into what to post now.

        Returns the groups to post, the held-back repeats whose cooldown ran
        out, and how many records were dropped for being over the limit.
        """
        with self._pending_lock:
            pending, self._pending = self._pending, []
            dropped, self._dropped = self._dropped, 0

        # Cooldowns that ran out. Their held-back repeats are reported with the
        # next post of the same error, or on a line of their own if there's none
        expired: dict[ErrorKey, _Held] = {}
        for key, held in list(self._held.items()):
            if now - held.sent_at >= held.cooldown:
                del self._held[key]
                if held.held > 0:
                    expired[key] = held

        groups: dict[ErrorKey, _Group] = {}
        for p in pending:
            held = self._held.get(p.key)
            if held is not None:
                held.held += 1
                held.last = p
                continue
            group = groups.get(p.key)
            if group is None:
                groups[p.key] = _Group(first=p, traceback=p.traceback)
            else:
                group.count += 1
                group.traceback = group.traceback or p.traceback
                if p.levelno > group.first.levelno:
                    group.first = replace(
                        group.first, levelno=p.levelno, levelname=p.levelname
                    )

        for key, group in groups.items():
            if key in expired:
                group.earlier = expired.pop(key).held
            self._held[key] = _Held(
                sent_at=now, cooldown=self._cooldown_for(key), last=group.first
            )
        while len(self._held) > _SLACK_MAX_KEYS:
            del self._held[next(iter(self._held))]
        if not self.summary:
            # Repeats are still counted on the error's next post, just never
            # posted on their own
            expired = {}
        return list(groups.values()), list(expired.values()), dropped

    def _take_pings(self, groups: list[_Group], now: float) -> bool:
        """Whether this post should ping the maintainer: it has an error that
        hasn't used up its pings. Counts a ping for each such error."""
        ping = False
        for g in groups:
            if g.first.levelno < logging.ERROR:
                continue
            sent, since = self._pings.pop(g.first.key, (0, now))
            if self.ping_reset_seconds and now - since >= self.ping_reset_seconds:
                sent, since = 0, now
            if not self.max_pings or sent < self.max_pings:
                sent += 1
                ping = True
            # Re-inserted so the oldest-used errors are the ones trimmed
            self._pings[g.first.key] = (sent, since)
        while len(self._pings) > _SLACK_MAX_KEYS:
            del self._pings[next(iter(self._pings))]
        return ping

    def _arm_expiry(self, loop: asyncio.AbstractEventLoop, now: float):
        """Makes sure held-back repeats are reported once their cooldown runs
        out, even if nothing else is logged by then."""
        due = [h.sent_at + h.cooldown for h in self._held.values() if h.held]
        if not due or not self.summary:
            return
        at = min(due) + 1
        if self._expiry_handle is not None:
            if self._expiry_handle.when() <= loop.time() + (at - now):
                return
            self._expiry_handle.cancel()
        self._expiry_handle = loop.call_later(
            max(at - now, 0), self._start_flush, loop, True
        )

    async def _flush(self, loop: asyncio.AbstractEventLoop):
        _in_slack_handler.set(True)
        now = time.monotonic()
        groups, expired, dropped = self._collect(now)
        self._arm_expiry(loop, now)
        if not groups and not expired and not dropped:
            return
        lines = [_line(g.first, g.count, g.earlier) for g in groups]
        lines += [_line(h.last, earlier=h.held) for h in expired]
        shown = lines[:_SLACK_MAX_GROUPS]
        if len(lines) > _SLACK_MAX_GROUPS:
            shown.append(f"and {len(lines) - _SLACK_MAX_GROUPS} more kinds")
        if dropped:
            shown.append(f"{dropped} more not shown (too many at once)")
        if len(lines) == 1 and not dropped:
            text = lines[0]
        else:
            total = (
                sum(g.count + g.earlier for g in groups)
                + sum(h.held for h in expired)
                + dropped
            )
            header = f"*{total} log message{'s' if total != 1 else ''}*"
            text = header + "\n" + "\n".join(f"• {line}" for line in shown)

        extra = [
            f"`{g.first.name}`\n```{g.traceback[-2900:]}```"
            for g in groups
            if g.traceback
        ][:_SLACK_MAX_TRACEBACKS]
        if self._take_pings(groups, now) and env.slack_maintainer_id:
            extra.append(f"cc <@{env.slack_maintainer_id}>")
        try:
            await send_heartbeat(text[:3000], extra)
        except Exception as e:
            # Not logging: that would just come back to this handler
            print(f"Failed to post log to Slack: {e}", file=sys.stderr)


def parse_level_name(level_name: str | int) -> int:
    if isinstance(level_name, int):
        return level_name
    name = level_name.upper()
    if name == "VERBOSE":
        name = "DEBUG"
    name_to_int = logging.getLevelNamesMapping()
    try:
        return name_to_int[name]
    except KeyError:
        raise ValueError(f"Invalid log level: {level_name}")


def setup_otel_logging():
    """Set up OpenTelemetry logging, using env vars for configuration."""
    resource_attributes = {
        "service.name": env.otel_service_name,
        "service.instance.id": uuid4().hex,
        "deployment.environment": env.environment,
        "host.name": uname().nodename,
    }
    commit_hash = environ.get("SOURCE_COMMIT")
    container_name = environ.get("COOLIFY_CONTAINER_NAME")
    deployment_url = environ.get("COOLIFY_URL")
    deployment_fqdn = environ.get("COOLIFY_FQDN")
    if commit_hash:
        resource_attributes["service.version"] = commit_hash
    if container_name:
        resource_attributes["container.name"] = container_name
    if deployment_url:
        resource_attributes["deployment.url"] = deployment_url
    if deployment_fqdn:
        resource_attributes["deployment.fqdn"] = deployment_fqdn
    provider = LoggerProvider(resource=Resource.create(resource_attributes))
    set_logger_provider(provider)

    auth_header = (
        "Basic " + b64encode(env.otel_logs_basic_auth.encode()).decode()
        if env.otel_logs_basic_auth
        else None
    )
    otlp_exporter = OTLPLogExporter(
        endpoint=env.otel_logs_url,
        headers={"Authorization": auth_header} if auth_header else {},
    )
    provider.add_log_record_processor(BatchLogRecordProcessor(otlp_exporter))

    # Don't allow DEBUG logs to be sent via HTTP, because that creates infinite recursive HTTP request logs
    log_level = max(parse_level_name(env.log_level_otel), logging.INFO)
    handler = LoggingHandler(level=log_level, logger_provider=provider)

    logging.getLogger().addHandler(handler)
    logging.info("Initialised OpenTelemetry logs exporter from environment variables")
