import asyncio
import logging

import pytest
from slack_sdk.errors import SlackApiError

from nephthys.utils import startup_checks as sc
from nephthys.utils.env import env


class FakeSlack:
    def __init__(self, channels, auth_error=None, admin=True):
        self.channels = channels
        self.auth_error = auth_error
        self.admin = admin

    async def auth_test(self, token):
        if self.auth_error:
            raise SlackApiError("nope", {"ok": False, "error": self.auth_error})
        return {"user_id": "U_BOT" if token.startswith("xoxb") else "U_USER"}

    async def users_info(self, user):
        return {"user": {"is_admin": self.admin}}

    async def users_conversations(self, user, **kwargs):
        return {"channels": [{"id": c} for c in self.channels[user]]}


def _setup(monkeypatch, slack):
    monkeypatch.setattr(env, "slack_client", slack)
    monkeypatch.setattr(env, "slack_bot_token", "xoxb-test")
    monkeypatch.setattr(env, "slack_user_token", "xoxp-test")
    monkeypatch.setattr(env, "slack_help_channel", "C_HELP")
    monkeypatch.setattr(env, "slack_bts_channel", "C_BTS")
    monkeypatch.setattr(env, "slack_ticket_channel", "C_TICKET")
    monkeypatch.setattr(env, "slack_heartbeat_channel", None)
    monkeypatch.setattr(env, "prometheus_api_key", None)
    monkeypatch.setattr(env, "_workspace_admin_available", "unchecked")
    monkeypatch.setattr(sc.ai, "ai_client", None)


def test_healthy_setup_logs_nothing(monkeypatch, caplog):
    joined = ["C_HELP", "C_BTS", "C_TICKET"]
    _setup(monkeypatch, FakeSlack({"U_BOT": joined, "U_USER": ["C_TICKET"]}))
    with caplog.at_level(logging.WARNING):
        asyncio.run(sc.run_startup_checks())
    assert caplog.records == []


def test_missing_channels_and_admin_are_logged(monkeypatch, caplog):
    slack = FakeSlack({"U_BOT": ["C_BTS", "C_TICKET"], "U_USER": []}, admin=False)
    _setup(monkeypatch, slack)
    with caplog.at_level(logging.WARNING):
        asyncio.run(sc.run_startup_checks())
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 3
    assert "isn't a workspace admin's" in messages[0]
    assert "The bot isn't in SLACK_HELP_CHANNEL" in messages[1]
    assert "isn't in SLACK_TICKET_CHANNEL" in messages[2]


def test_rejected_token_stops_startup(monkeypatch):
    _setup(monkeypatch, FakeSlack({}, auth_error="invalid_auth"))
    with pytest.raises(RuntimeError, match="SLACK_BOT_TOKEN.*invalid_auth"):
        asyncio.run(sc.run_startup_checks())


def test_slack_outage_does_not_stop_startup(monkeypatch):
    _setup(monkeypatch, FakeSlack({}, auth_error="ratelimited"))
    asyncio.run(sc.run_startup_checks())


def test_no_user_token_is_fine(monkeypatch, caplog):
    joined = ["C_HELP", "C_BTS", "C_TICKET"]
    _setup(monkeypatch, FakeSlack({"U_BOT": joined}))
    monkeypatch.setattr(env, "slack_user_token", None)
    with caplog.at_level(logging.WARNING):
        asyncio.run(sc.run_startup_checks())
    assert caplog.records == []
