import asyncio

from nephthys.utils import knowledge as kb
from nephthys.utils.env import env
from nephthys.views.home import AppHomeView
from nephthys.views.home.components.header import header_buttons


def _tabs():
    buttons = header_buttons(AppHomeView.DASHBOARD).build()["elements"]
    return [button["action_id"] for button in buttons]


def test_plus_ignores_the_knowledge_base(monkeypatch):
    monkeypatch.setattr(env, "sharp", False)
    monkeypatch.setattr(env, "kb_url", "http://kb.test")
    monkeypatch.setattr(env, "kb_api_key", "kb_x")
    assert not kb.enabled()
    assert AppHomeView.KNOWLEDGE.id not in _tabs()


def test_sharp_turns_it_on(monkeypatch):
    monkeypatch.setattr(env, "sharp", True)
    monkeypatch.setattr(env, "kb_url", "http://kb.test")
    monkeypatch.setattr(env, "kb_api_key", "kb_x")
    assert kb.enabled()
    assert AppHomeView.KNOWLEDGE.id in _tabs()


def test_embedded_knowledge_base_answers_without_a_socket(monkeypatch):
    from knowledge import config as kb_config

    monkeypatch.setattr(kb_config, "EMBEDDINGS", False)
    monkeypatch.setattr(env, "sharp", True)
    monkeypatch.setattr(env, "kb_embedded", True)
    monkeypatch.setattr(env, "kb_url", "http://knowledge")
    monkeypatch.setattr(env, "kb_api_key", "kb_x")
    monkeypatch.setattr(kb, "_http", None)

    # No server is listening anywhere, so this only works through the ASGI app
    health = asyncio.run(kb.request("GET", "/health"))
    monkeypatch.setattr(kb, "_http", None)
    assert health["embeddings"] is False
    assert "database" in health


def test_source_sync_waits_longer_than_everyday_calls(monkeypatch):
    import httpx

    waited = {}

    def stopwatch(req: httpx.Request) -> httpx.Response:
        waited[req.method] = req.extensions["timeout"]["read"]
        return httpx.Response(200, json={"unchanged": True})

    monkeypatch.setattr(env, "sharp", True)
    monkeypatch.setattr(env, "kb_url", "http://kb.test")
    monkeypatch.setattr(env, "kb_api_key", "kb_x")
    monkeypatch.setattr(
        kb,
        "_http",
        httpx.AsyncClient(
            base_url="http://kb.test", transport=httpx.MockTransport(stopwatch)
        ),
    )

    async def both():
        await kb.request("GET", "/v1/spaces")
        await kb.sync_source("dev", "faq-canvas/F1", {"format": "qa", "entries": []})

    asyncio.run(both())
    assert waited == {"GET": kb.TIMEOUT_SECONDS, "PUT": kb.SYNC_TIMEOUT_SECONDS}
