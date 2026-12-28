import asyncio
from unittest.mock import AsyncMock

import pytest
from slack_sdk.errors import SlackApiError
from slack_sdk.web.slack_response import SlackResponse

from nephthys.utils.env import env


def _error(code: str) -> SlackApiError:
    response = SlackResponse(
        client=None,
        http_verb="POST",
        api_url="https://slack.com/api/auth.test",
        req_args={},
        data={"ok": False, "error": code},
        headers={},
        status_code=200,
    )
    return SlackApiError(code, response)


@pytest.mark.parametrize("code", ["token_revoked", "account_inactive", "invalid_auth"])
def test_dead_user_token_disables_admin_features(monkeypatch, code):
    auth_test = AsyncMock(side_effect=_error(code))
    users_info = AsyncMock()
    monkeypatch.setattr(env, "slack_user_token", "xoxp-dead")
    monkeypatch.setattr(env, "_workspace_admin_available", "unchecked")
    monkeypatch.setattr(env.slack_client, "auth_test", auth_test)
    monkeypatch.setattr(env.slack_client, "users_info", users_info)

    assert asyncio.run(env.workspace_admin_available()) is False
    # Cached, so a dead token is only checked once
    assert asyncio.run(env.workspace_admin_available()) is False
    assert auth_test.await_count == 1
    users_info.assert_not_awaited()
