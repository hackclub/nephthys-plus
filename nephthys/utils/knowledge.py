# Nephthys as a client of the knowledge base service (knowledge/).
#
# Everything a person does in Slack (the Knowledge tab, review buttons in the BTS
# channel, the message shortcut) is sent to the knowledge base acting as that
# person (`KB-Acting-As: slack:<id>`), so the knowledge base decides what they're
# allowed to do. Nephthys never checks roles itself.
#
# The knowledge base tells Nephthys about proposals through a webhook, which
# Nephthys registers for itself on startup (see ensure_webhook).
import logging
from typing import Any

import httpx

from nephthys.database.tables import AppSetting
from nephthys.database.tables import User
from nephthys.utils.env import env

WEBHOOK_PATH = "/kb/webhook"
WEBHOOK_SECRET_KEY = "kb_webhook_secret"
WEBHOOK_EVENTS = [
    "proposal.created",
    "proposal.approved",
    "proposal.rejected",
    "proposal.withdrawn",
]
TIMEOUT_SECONDS = 10
# A source sync embeds every entry it hasn't seen before. The first sync of a
# big FAQ on a cold pod (model still loading, no CPU request) takes minutes
SYNC_TIMEOUT_SECONDS = 300

_http: httpx.AsyncClient | None = None


class KBError(Exception):
    def __init__(self, status: int, error: str, detail: str | None = None):
        super().__init__(f"{status} {error}: {detail or ''}")
        self.status = status
        self.error = error
        self.detail = detail


def enabled() -> bool:
    return bool(env.sharp and env.kb_url and env.kb_api_key)


def _client() -> httpx.AsyncClient:
    global _http
    if _http is None:
        transport = None
        if env.kb_embedded:
            # Straight into the app, no socket: Nephthys calls the knowledge
            # base during startup, before uvicorn is listening
            from knowledge.api import app as kb_app

            transport = httpx.ASGITransport(app=kb_app)
        _http = httpx.AsyncClient(
            base_url=env.kb_url or "", timeout=TIMEOUT_SECONDS, transport=transport
        )
    return _http


async def request(
    method: str,
    path: str,
    *,
    slack_id: str | None = None,
    json: Any = None,
    params: dict[str, Any] | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> Any:
    """Calls the knowledge base, acting for slack_id if given. Raises KBError
    with the API's error code on anything but success."""
    if not enabled():
        raise KBError(
            503, "not_configured", "SHARP, KB_URL and KB_API_KEY aren't all set"
        )
    headers = {"Authorization": f"Bearer {env.kb_api_key}"}
    if slack_id:
        headers["KB-Acting-As"] = f"slack:{slack_id}"
    try:
        res = await _client().request(
            method, path, headers=headers, json=json, params=params, timeout=timeout
        )
    except httpx.HTTPError as e:
        logging.error(f"Knowledge base request failed: {method} {path}: {e!r}")
        raise KBError(503, "unreachable", "The knowledge base isn't responding")
    if res.status_code >= 400:
        try:
            data = res.json()
        except ValueError:
            data = {}
        raise KBError(res.status_code, data.get("error", "error"), data.get("detail"))
    return res.json()


# --- what a person can do ---------------------------------------------------


async def me(slack_id: str) -> dict[str, Any] | None:
    """The person's spaces and permissions, or None if they have no access."""
    try:
        return await request("GET", "/v1/me", slack_id=slack_id)
    except KBError as e:
        if e.error == "unknown_person":
            return None
        raise


def spaces_with(me_data: dict[str, Any] | None, permission: str) -> list[str]:
    if not me_data:
        return []
    return [s["slug"] for s in me_data["spaces"] if permission in s["permissions"]]


def default_space(choices: list[str]) -> str | None:
    if env.kb_space in choices:
        return env.kb_space
    return choices[0] if choices else None


# --- calls used by the Slack UI ---------------------------------------------


async def search(
    slack_id: str | None, space: str, query: str, k: int = 8
) -> list[dict]:
    """Search as a person, or with slack_id None as Nephthys itself (public
    entries only, unless the client was given read_internal)."""
    data = await request(
        "GET",
        f"/v1/spaces/{space}/search",
        slack_id=slack_id,
        params={"q": query, "k": k},
    )
    return data["results"]


async def get_entry(slack_id: str, space: str, entry_id: int) -> dict:
    return await request(
        "GET", f"/v1/spaces/{space}/entries/{entry_id}", slack_id=slack_id
    )


async def update_entry(
    slack_id: str, space: str, entry_id: int, changes: dict[str, Any]
) -> dict:
    return await request(
        "PATCH",
        f"/v1/spaces/{space}/entries/{entry_id}",
        slack_id=slack_id,
        json=changes,
    )


async def delete_entry(slack_id: str, space: str, entry_id: int) -> None:
    await request("DELETE", f"/v1/spaces/{space}/entries/{entry_id}", slack_id=slack_id)


async def propose(slack_id: str, space: str, proposal: dict[str, Any]) -> dict:
    # A helper proposing something close to an existing entry should still be
    # able to; the reviewer decides
    return await request(
        "POST",
        f"/v1/spaces/{space}/proposals",
        slack_id=slack_id,
        json=proposal,
        params={"allow_duplicate": "true"},
    )


async def get_proposal(slack_id: str, space: str, proposal_id: int) -> dict:
    return await request(
        "GET", f"/v1/spaces/{space}/proposals/{proposal_id}", slack_id=slack_id
    )


async def list_proposals(
    slack_id: str, space: str, *, mine: bool, limit: int = 10
) -> list[dict]:
    data = await request(
        "GET",
        f"/v1/spaces/{space}/proposals",
        slack_id=slack_id,
        params={"status": "pending", "mine": str(mine).lower(), "limit": limit},
    )
    return data["proposals"]


async def approve(
    slack_id: str, space: str, proposal_id: int, overrides: dict[str, Any] | None = None
) -> dict:
    return await request(
        "POST",
        f"/v1/spaces/{space}/proposals/{proposal_id}/approve",
        slack_id=slack_id,
        json=overrides or {},
    )


async def reject(slack_id: str, space: str, proposal_id: int, note: str | None) -> dict:
    return await request(
        "POST",
        f"/v1/spaces/{space}/proposals/{proposal_id}/reject",
        slack_id=slack_id,
        json={"note": note} if note else {},
    )


async def withdraw(slack_id: str, space: str, proposal_id: int) -> dict:
    return await request(
        "POST",
        f"/v1/spaces/{space}/proposals/{proposal_id}/withdraw",
        slack_id=slack_id,
    )


async def list_members(slack_id: str, space: str) -> list[dict]:
    data = await request("GET", f"/v1/spaces/{space}/members", slack_id=slack_id)
    return data["members"]


async def set_member(
    slack_id: str, space: str, member_slack_id: str, role: str | None, name: str | None
) -> None:
    path = f"/v1/spaces/{space}/members/slack:{member_slack_id}"
    if role is None:
        await request("DELETE", path, slack_id=slack_id)
    else:
        await request("PUT", path, slack_id=slack_id, json={"role": role, "name": name})


async def ingest_space() -> str | None:
    """The space Nephthys adds things to on its own (the FAQ canvas, answers
    from resolved tickets): KB_SPACE, or the first it has ingest on."""
    if env.kb_space:
        return env.kb_space
    spaces = (await request("GET", "/v1/spaces"))["spaces"]
    return next((s["slug"] for s in spaces if "ingest" in s["permissions"]), None)


async def _ingest_spaces() -> list[str]:
    spaces = (await request("GET", "/v1/spaces"))["spaces"]
    return [s["slug"] for s in spaces if "ingest" in s["permissions"]]


async def sync_helpers() -> None:
    """Gives every Nephthys helper the helper role. Admins stay admins."""
    if not enabled():
        return
    try:
        spaces = await _ingest_spaces()
        helpers = await User.objects().where(User.helper.eq(True))
        for space in spaces:
            for user in helpers:
                await request(
                    "PUT",
                    f"/v1/spaces/{space}/helpers/slack:{user.slack_id}",
                    json={"name": user.username},
                )
    except KBError as e:
        logging.error(f"Couldn't give helpers knowledge base access: {e}")


async def remove_helpers(slack_ids: list[str]) -> None:
    if not enabled() or not slack_ids:
        return
    try:
        for space in await _ingest_spaces():
            for slack_id in slack_ids:
                await request("DELETE", f"/v1/spaces/{space}/helpers/slack:{slack_id}")
    except KBError as e:
        logging.error(f"Couldn't remove former helpers from the knowledge base: {e}")


async def sync_source(space: str, ref: str, body: dict[str, Any]) -> dict:
    return await request(
        "PUT",
        f"/v1/spaces/{space}/sources/{ref}",
        json=body,
        timeout=SYNC_TIMEOUT_SECONDS,
    )


# --- webhook ----------------------------------------------------------------


async def webhook_secret() -> str | None:
    row = await AppSetting.objects().where(AppSetting.key == WEBHOOK_SECRET_KEY).first()
    return row.value if row else None


async def _save_secret(secret: str) -> None:
    await AppSetting.insert(
        AppSetting(key=WEBHOOK_SECRET_KEY, value=secret)
    ).on_conflict(target=AppSetting.key, action="DO UPDATE", values=[AppSetting.value])


async def ensure_webhook() -> None:
    """Makes sure the knowledge base will tell us about proposals in every
    space Nephthys has access to. Re-registers when spaces were added, or when
    we lost the secret. Safe to run often."""
    if not enabled():
        return
    url = env.base_url.rstrip("/") + WEBHOOK_PATH
    try:
        spaces = sorted(
            s["slug"] for s in (await request("GET", "/v1/spaces"))["spaces"]
        )
        if not spaces:
            logging.warning("Nephthys has no grants in the knowledge base yet")
            return
        hooks = [
            h
            for h in (await request("GET", "/v1/webhooks"))["webhooks"]
            if h["url"] == url
        ]
        secret = await webhook_secret()
        current = next(
            (
                h
                for h in hooks
                if h["active"]
                and sorted(h["spaces"]) == spaces
                and set(WEBHOOK_EVENTS) <= set(h["events"])
            ),
            None,
        )
        if current and secret:
            return
        for hook in hooks:
            await request("DELETE", f"/v1/webhooks/{hook['id']}")
        created = await request(
            "POST",
            "/v1/webhooks",
            json={"url": url, "events": WEBHOOK_EVENTS, "spaces": spaces},
        )
        await _save_secret(created["secret"])
        logging.info(f"Registered knowledge base webhook for {', '.join(spaces)}")
    except KBError as e:
        logging.error(f"Couldn't register the knowledge base webhook: {e}")


def slack_id_of(person: dict[str, Any] | None) -> str | None:
    """The Slack user ID among a person's identities, if they have one."""
    for identity in (person or {}).get("identities") or []:
        provider, _, external_id = identity.partition(":")
        if provider == "slack" and external_id:
            return external_id
    return None
