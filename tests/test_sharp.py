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
