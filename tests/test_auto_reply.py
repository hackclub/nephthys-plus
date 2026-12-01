import pytest

from nephthys.utils.auto_reply import matches_slack_id_question


@pytest.mark.parametrize(
    "text",
    [
        "what's my slack id?",
        "how to know my id slack",
        "where find slack id (test)",
        "Where do I find my Slack ID",
        "what is my member id",
        "how do I get a user id",
        "where can I find my slack user id",
    ],
)
def test_slack_id_questions(text):
    assert matches_slack_id_question(text)


@pytest.mark.parametrize(
    "text",
    [
        "where can I find some instructions on how to set up a slack bot/self bot? (if it's written somewhere)",
        "... reach out to us on Slack or email and include the Ray ID below. Ray ID: a62620a868e3",
        "how do I set up a slack bot/self bot?",
        "slack is down for me",
        "",
    ],
)
def test_not_slack_id_questions(text):
    assert not matches_slack_id_question(text)
