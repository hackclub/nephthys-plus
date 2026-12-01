from nephthys.utils.decision_backend import decide


def test_no_votes_uses_default():
    assert decide([], "local") == "local"


def test_majority_wins():
    assert decide(["jev", "jev", "local"], "local") == "jev"
    assert decide(["local", "local", "jev"], "jev") == "local"


def test_tie_uses_default():
    assert decide(["jev", "local"], "local") == "local"
    assert decide(["jev", "local"], "jev") == "jev"


def test_unknown_votes_ignored():
    assert decide(["bogus"], "local") == "local"
