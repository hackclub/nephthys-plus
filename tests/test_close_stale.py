from nephthys.tasks.close_stale import poster_unanswered

OPENER = "U1"


def test_poster_last_is_unanswered():
    msgs = [{"user": OPENER}, {"user": "U2"}, {"user": OPENER}]
    assert poster_unanswered(msgs, OPENER)


def test_helper_last_is_answered():
    assert not poster_unanswered([{"user": OPENER}, {"user": "U2"}], OPENER)


def test_bot_messages_are_ignored():
    msgs = [{"user": OPENER}, {"user": "U2"}, {"user": "B", "bot_id": "B1"}]
    assert not poster_unanswered(msgs, OPENER)


def test_empty_thread():
    assert not poster_unanswered([], OPENER)
