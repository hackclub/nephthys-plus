"""Calls to the knowledge base, always as the signed-in person."""

from typing import Any

import httpx

from dashboard import config

TIMEOUT_SECONDS = 15

_http: httpx.AsyncClient | None = None


class KBError(Exception):
    def __init__(self, status: int, error: str, detail: Any = None):
        super().__init__(f"{status} {error}: {detail or ''}")
        self.status = status
        self.error = error
        self.detail = detail


def _client() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(base_url=config.KB_URL, timeout=TIMEOUT_SECONDS)
    return _http


async def close() -> None:
    if _http is not None:
        await _http.aclose()


async def call(
    slack_id: str,
    method: str,
    path: str,
    *,
    json: Any = None,
    params: dict[str, Any] | None = None,
) -> Any:
    headers = {
        "Authorization": f"Bearer {config.KB_API_KEY}",
        "KB-Acting-As": f"slack:{slack_id}",
    }
    try:
        res = await _client().request(
            method, path, headers=headers, json=json, params=params
        )
    except httpx.HTTPError:
        raise KBError(503, "unreachable", "The knowledge base isn't responding")
    if res.status_code >= 400:
        try:
            data = res.json()
        except ValueError:
            data = {}
        raise KBError(res.status_code, data.get("error", "error"), data.get("detail"))
    return res.json()
