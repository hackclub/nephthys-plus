import asyncio

from nephthys.events import message_creation as mc
from nephthys.utils.env import env

HELP = "C_HELP"


def _setup(monkeypatch, *, can_delete=True, enabled=True):
    deleted: list[dict] = []

    async def fake_can_delete():
        return can_delete

    async def fake_delete(ts, channel, reason, actor_slack_id=None):
        deleted.append({"ts": ts, "channel": channel})
        return True

    monkeypatch.setattr(env, "slack_help_channel", HELP)
    monkeypatch.setattr(env, "delete_slackbot_responses", enabled)
    monkeypatch.setattr(mc.prometheus, "can_delete_others", fake_can_delete)
    monkeypatch.setattr(mc.prometheus, "delete_message", fake_delete)
    return deleted


def _event(channel=HELP):
    return {
        "type": "message",
        "subtype": "slackbot_response",
        "user": "USLACKBOT",
        "channel": channel,
        "ts": "1790000000.000100",
        "text": "check the FAQ!",
    }


def test_slackbot_response_in_help_channel_is_deleted(monkeypatch):
    deleted = _setup(monkeypatch)
    asyncio.run(mc.on_message(_event(), client=None))  # type: ignore[arg-type]
    assert deleted == [{"ts": "1790000000.000100", "channel": HELP}]


def test_switch_off_keeps_it(monkeypatch):
    deleted = _setup(monkeypatch, enabled=False)
    asyncio.run(mc.on_message(_event(), client=None))  # type: ignore[arg-type]
    assert deleted == []


def test_no_delete_access_keeps_it(monkeypatch):
    deleted = _setup(monkeypatch, can_delete=False)
    asyncio.run(mc.on_message(_event(), client=None))  # type: ignore[arg-type]
    assert deleted == []


def test_other_channels_are_left_alone(monkeypatch):
    deleted = _setup(monkeypatch)
    asyncio.run(mc.on_message(_event("C_OTHER"), client=None))  # type: ignore[arg-type]
    assert deleted == []


def test_thread_replies_are_left_alone(monkeypatch):
    deleted = _setup(monkeypatch)
    event = {**_event(), "thread_ts": "1789999999.000100"}
    asyncio.run(mc.on_message(event, client=None))  # type: ignore[arg-type]
    assert deleted == []
