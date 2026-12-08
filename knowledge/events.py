# Events and webhooks, so any bot or tool can react to changes (post a new
# proposal to a review channel, refresh a home page) without the knowledge base
# knowing anything about them.
#
# Events go into kb_event, and one kb_delivery row per matching webhook, in the
# same request that made the change. A background loop sends due deliveries,
# retrying with backoff; claiming rows with SKIP LOCKED keeps several replicas
# from sending the same one.
#
# Who receives what: a webhook only gets events for spaces its client holds a
# grant on. Events about internal entries and all proposal events also need the
# client to have read_internal there, or be allowed to act for people.
#
# Each request is signed: `KB-Signature: t=<unix time>,v1=<hex>` where v1 is
# HMAC-SHA256 of "<t>.<raw body>" with the webhook's secret.
import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime
from datetime import UTC
from typing import Any
from typing import TYPE_CHECKING

import httpx

from knowledge.tables import Event

if TYPE_CHECKING:
    from knowledge.store import Actor

EVENT_TYPES = (
    "entry.created",
    "entry.updated",
    "entry.archived",
    "source.synced",
    "proposal.created",
    "proposal.approved",
    "proposal.rejected",
    "proposal.withdrawn",
)
POLL_SECONDS = 3
BATCH = 20
TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 12
MAX_BACKOFF_SECONDS = 3600


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Can't serialise {type(value).__name__}")


def to_json(data: Any) -> str:
    return json.dumps(data, default=_json_default, ensure_ascii=False)


async def describe_actor(actor: "Actor") -> dict[str, Any]:
    described: dict[str, Any] = {"client": None, "person": None}
    if actor.client_id is not None:
        rows = await Event.raw(
            "SELECT name FROM kb_client WHERE id = {}", actor.client_id
        )
        described["client"] = rows[0]["name"] if rows else None
    if actor.person_id is not None:
        rows = await Event.raw(
            "SELECT p.id, p.name, "
            "coalesce(array_agg(i.provider || ':' || i.external_id) "
            "FILTER (WHERE i.id IS NOT NULL), ARRAY[]::text[]) AS identities "
            "FROM kb_person p LEFT JOIN kb_identity i ON i.person_id = p.id "
            "WHERE p.id = {} GROUP BY p.id",
            actor.person_id,
        )
        if rows:
            described["person"] = {
                "id": rows[0]["id"],
                "name": rows[0]["name"],
                "identities": rows[0]["identities"],
            }
    return described


async def emit(
    type_: str,
    space_id: int,
    data: dict[str, Any],
    actor: "Actor",
    *,
    public: bool,
) -> None:
    """Record an event and queue it for every webhook that should get it.
    `public` is False for anything about internal entries or proposals."""
    payload = {
        "type": type_,
        "data": data,
        "actor": await describe_actor(actor),
        "created_at": datetime.now(UTC).isoformat(),
    }
    # Round-trip through JSON so datetimes become strings before Postgres sees them
    payload = json.loads(to_json(payload))
    rows = await Event.raw(
        "INSERT INTO kb_event (type, space_id, payload) VALUES ({}, {}, {}::jsonb) "
        "RETURNING id",
        type_,
        space_id,
        json.dumps(payload),
    )
    event_id = rows[0]["id"]
    await Event.raw(
        "INSERT INTO kb_delivery (webhook_id, event_id) "
        "SELECT w.id, {} FROM kb_webhook w "
        "JOIN kb_client c ON c.id = w.client_id "
        "JOIN kb_grant g ON g.client_id = c.id AND g.space_id = {} "
        "WHERE w.active AND NOT c.disabled "
        "AND {} = ANY(w.events) AND {} = ANY(w.space_ids) "
        "AND ({} OR 'read_internal' = ANY(g.scopes) "
        "OR cardinality(c.act_as_providers) > 0)",
        event_id,
        space_id,
        type_,
        space_id,
        public,
    )


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={mac.hexdigest()}"


def backoff_seconds(attempts: int) -> int:
    return min(10 * 2 ** max(attempts - 1, 0), MAX_BACKOFF_SECONDS)


async def _claim() -> list[dict[str, Any]]:
    # Push claimed rows into the future first, so a crash mid-send just means
    # they're retried later, and other replicas skip them meanwhile.
    return await Event.raw(
        "UPDATE kb_delivery d SET next_attempt_at = now() + interval '2 minutes' "
        "FROM kb_webhook w, kb_event e "
        "WHERE d.id IN (SELECT id FROM kb_delivery WHERE status = 'pending' "
        "AND next_attempt_at <= now() ORDER BY next_attempt_at LIMIT {} "
        "FOR UPDATE SKIP LOCKED) "
        "AND w.id = d.webhook_id AND e.id = d.event_id "
        "RETURNING d.id, d.attempts, w.url, w.secret, w.active, e.type, e.payload",
        BATCH,
    )


async def _send(http: httpx.AsyncClient, delivery: dict[str, Any]) -> None:
    payload = delivery["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    body = to_json({"id": delivery["id"], **payload}).encode("utf-8")
    attempts = delivery["attempts"] + 1
    error = None
    if not delivery["active"]:
        error = "webhook disabled"
    else:
        try:
            res = await http.post(
                delivery["url"],
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "nephthys-knowledge-webhooks",
                    "KB-Event": delivery["type"],
                    "KB-Delivery": str(delivery["id"]),
                    "KB-Signature": sign(delivery["secret"], int(time.time()), body),
                },
            )
            if res.status_code >= 300:
                error = f"HTTP {res.status_code}"
        except httpx.HTTPError as e:
            error = f"{type(e).__name__}: {e}"[:500]

    if error is None:
        await Event.raw(
            "UPDATE kb_delivery SET status = 'delivered', attempts = {}, "
            "delivered_at = now(), last_error = NULL WHERE id = {}",
            attempts,
            delivery["id"],
        )
        return
    give_up = attempts >= MAX_ATTEMPTS or not delivery["active"]
    await Event.raw(
        "UPDATE kb_delivery SET status = {}, attempts = {}, last_error = {}, "
        "next_attempt_at = now() + make_interval(secs => {}) WHERE id = {}",
        "failed" if give_up else "pending",
        attempts,
        error,
        float(backoff_seconds(attempts)),
        delivery["id"],
    )


async def run_deliveries(stop: asyncio.Event) -> None:
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as http:
        while not stop.is_set():
            try:
                due = await _claim()
                await asyncio.gather(*(_send(http, d) for d in due))
            except Exception:
                logging.exception("Webhook delivery loop failed")
                due = []
            if len(due) < BATCH:
                try:
                    await asyncio.wait_for(stop.wait(), POLL_SECONDS)
                except TimeoutError:
                    pass
