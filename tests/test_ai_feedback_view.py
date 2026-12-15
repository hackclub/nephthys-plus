import asyncio
from datetime import datetime
from datetime import UTC
from types import SimpleNamespace
from typing import Any
from typing import cast
from unittest.mock import AsyncMock

import pytest
from piccolo.engine.sqlite import SQLiteEngine
from slack_sdk.web.async_client import AsyncWebClient

from nephthys.actions.ai_feedback import navigate_ai_feedback
from nephthys.actions.ai_feedback import open_ai_feedback_modal
from nephthys.database.tables import AiResponse
from nephthys.database.tables import User
from nephthys.utils.env import env
from nephthys.views.home.ai_feedback import get_ai_feedback_modal
from nephthys.views.home.ai_feedback import get_ai_feedback_view


@pytest.fixture
def setup(monkeypatch, tmp_path):
    db = SQLiteEngine(path=str(tmp_path / "ai_feedback.db"))
    for table in (User, AiResponse):
        monkeypatch.setattr(table._meta, "_db", db)
    monkeypatch.setattr(env, "app_title", "helper heidi")
    client = SimpleNamespace(views_publish=AsyncMock(), views_open=AsyncMock())
    monkeypatch.setattr(env, "slack_client", cast(AsyncWebClient, client))
    User.create_table().run_sync()
    AiResponse.create_table().run_sync()
    return client


async def save_answer(**overrides: Any) -> AiResponse:
    values: dict[str, Any] = dict(
        channel_id="C_HELP",
        message_ts="2.0",
        thread_ts="1.0",
        program="help",
        question="How do I submit my project?",
        response="An incorrect answer",
        model="test-model",
    )
    values.update(overrides)
    answer = AiResponse(**values)
    await answer.save()
    return answer


async def make_user(helper: bool = True, slack_id: str = "U_HELPER") -> User:
    user = User(slack_id=slack_id, helper=helper, admin=False)
    await user.save()
    return user


def texts(view: dict) -> list[str]:
    found = []

    def walk(block: Any) -> None:
        if isinstance(block, dict):
            for key in ("text", "plain_text"):
                value = block.get(key)
                if isinstance(value, str):
                    found.append(value)
            for value in block.values():
                walk(value)
        elif isinstance(block, list):
            for item in block:
                walk(item)

    walk(view.get("blocks", []))
    return found


def action_ids(view: dict) -> list[str]:
    found = []

    def walk(block: Any) -> None:
        if isinstance(block, dict):
            value = block.get("action_id")
            if isinstance(value, str):
                found.append(value)
            for child in block.values():
                walk(child)
        elif isinstance(block, list):
            for item in block:
                walk(item)

    walk(view.get("blocks", []))
    return found


def test_non_helpers_only_see_the_error_screen(setup):
    for user in (None, User(id=3, slack_id="U_HELPER", helper=False)):
        view = asyncio.run(get_ai_feedback_view(user))
        joined = "\n".join(texts(view))
        assert "helpers only" in joined
        assert "How do I submit my project?" not in joined


def test_reported_answers_listed_with_feedback(setup):
    async def scenario():
        helper = await make_user()
        old = await save_answer(
            message_ts="2.0",
            rejected_by="U_HELPER",
            reason="Wrong deadline",
            rejected_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        )
        await save_answer(message_ts="3.0", reason=None)
        latest = await save_answer(
            message_ts="4.0",
            question="Where is the deadline?",
            rejected_by="U_HELPER",
            reason="Deadline is actually Friday",
            rejected_at=datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
            removed_at=datetime(2026, 12, 2, 12, 5, tzinfo=UTC),
        )

        view = await get_ai_feedback_view(helper, filt="reported")
        joined = "\n".join(texts(view))
        assert "2 reported wrong" in joined
        # Newest rejection first
        assert joined.index("Deadline is actually Friday") < joined.index(
            "Wrong deadline"
        )
        assert "reported by <@U_HELPER>" in joined
        assert "`test-model`" in joined
        assert "Where is the deadline?" in joined
        assert old.question in joined
        assert "Not reported" not in joined
        assert "ai-feedback-view" in action_ids(view)
        assert f"ai-feedback-open-{latest.id}" in action_ids(view)
        assert "ai-feedback-filter-all" in action_ids(view)
        assert latest.id

    asyncio.run(scenario())


def test_all_filter_includes_unreported_answers(setup):
    async def scenario():
        helper = await make_user()
        await save_answer(
            message_ts="2.0",
            rejected_by="U_HELPER",
            reason="Wrong deadline",
            rejected_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        )
        unreported = await save_answer(
            message_ts="3.0", question="Never reported question"
        )

        view = await get_ai_feedback_view(helper, filt="all")
        joined = "\n".join(texts(view))
        assert "2 saved AI answers" in joined
        assert "Wrong deadline" in joined
        assert "Never reported question" in joined
        assert "Not reported" in joined
        # Newest saved answer first
        assert joined.index("Never reported question") < joined.index("Wrong deadline")
        assert unreported.id

    asyncio.run(scenario())


def test_empty_states(setup):
    async def scenario():
        helper = await make_user()
        for filt, title in (
            ("reported", "no reported answers yet"),
            ("all", "no saved AI answers yet"),
        ):
            view = await get_ai_feedback_view(helper, filt=filt)
            assert title in "\n".join(texts(view))

    asyncio.run(scenario())


def test_pagination_and_filter_navigation(setup):
    async def scenario():
        helper = await make_user()
        for i in range(17):
            await save_answer(
                message_ts=f"{i}.0",
                question=f"question {i}",
                rejected_by="U_HELPER",
                reason=f"reason {i}",
                rejected_at=datetime(2026, 12, 1, 12, i, tzinfo=UTC),
            )

        page_two = await get_ai_feedback_view(helper, filt="reported", page=2)
        joined = "\n".join(texts(page_two))
        assert "17 reported wrong" in joined
        assert "question 16" not in joined  # first page holds the newest 15
        assert "question 1" in joined
        assert "question 0" in joined
        assert "ai-feedback-page-reported-2" in action_ids(page_two)

        # A page button keeps the current filter and renders through the app
        # home machinery, including the stale-request guard.
        client = setup
        body = {
            "user": {"id": "U_HELPER"},
            "actions": [{"action_id": "ai-feedback-page-reported-2"}],
        }
        await navigate_ai_feedback(AsyncMock(), body, cast(AsyncWebClient, client))
        published = client.views_publish.await_args_list[-1].kwargs["view"]
        assert "question 1" in "\n".join(texts(published))
        assert "question 16" not in "\n".join(texts(published))
        user = await User.objects().where(User.slack_id == "U_HELPER").first()
        assert user is not None
        assert user.app_home_last_view == "ai-feedback"

        # A filter button resets to page 1 of the new filter.
        body["actions"][0]["action_id"] = "ai-feedback-filter-all"
        await navigate_ai_feedback(AsyncMock(), body, cast(AsyncWebClient, client))
        published = client.views_publish.await_args_list[-1].kwargs["view"]
        assert "2 saved AI answers" not in "\n".join(texts(published))
        assert "17 saved AI answers" in "\n".join(texts(published))

    asyncio.run(scenario())


def test_details_modal(setup):
    async def scenario():
        await make_user()
        await make_user(helper=False, slack_id="U_PLEB")
        record = await save_answer(
            message_ts="2.0",
            question="How do I submit my project?",
            response="An incorrect answer",
            rejected_by="U_HELPER",
            reason="Wrong deadline",
            rejected_at=datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
            removed_at=datetime(2026, 12, 2, 12, 5, tzinfo=UTC),
        )
        assert get_ai_feedback_modal(record)["type"] == "modal"
        modal = get_ai_feedback_modal(record)
        modal_text = "\n".join(texts(modal))
        assert "How do I submit my project?" in modal_text
        assert "An incorrect answer" in modal_text
        assert "Wrong deadline" in modal_text
        assert "test-model" in modal_text
        assert "https://hackclub.slack.com/archives/C_HELP/p20" in "".join(
            str(block) for block in modal["blocks"]
        )

        client = setup
        body: dict[str, Any] = {
            "user": {"id": "U_HELPER"},
            "actions": [{"value": str(record.id)}],
            "trigger_id": "trigger",
        }
        await open_ai_feedback_modal(AsyncMock(), body, cast(AsyncWebClient, client))
        opened = client.views_open.await_args.kwargs["view"]
        assert "An incorrect answer" in "\n".join(texts(opened))

        # Non-helpers and missing records never open anything.
        client.views_open.reset_mock()
        body["user"]["id"] = "U_PLEB"
        await open_ai_feedback_modal(AsyncMock(), body, cast(AsyncWebClient, client))
        client.views_open.assert_not_awaited()

        body["user"]["id"] = "U_HELPER"
        body["actions"][0]["value"] = "9999"
        await open_ai_feedback_modal(AsyncMock(), body, cast(AsyncWebClient, client))
        client.views_open.assert_not_awaited()

    asyncio.run(scenario())


def test_non_helper_cannot_navigate(setup):
    async def scenario():
        await make_user(helper=False, slack_id="U_PLEB")
        client = setup
        body = {
            "user": {"id": "U_PLEB"},
            "actions": [{"action_id": "ai-feedback-filter-all"}],
        }
        await navigate_ai_feedback(AsyncMock(), body, cast(AsyncWebClient, client))
        published = client.views_publish.await_args_list[-1].kwargs["view"]
        assert "helpers only" in "\n".join(texts(published))
        assert "How do I submit my project?" not in "\n".join(texts(published))

    asyncio.run(scenario())
