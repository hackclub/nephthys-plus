import pytest

from nephthys.actions.resolve import is_junk_post


@pytest.mark.parametrize(
    "text", ["test", "Hello test", "this is a test post", "Testing 123", "hi, test!"]
)
def test_junk(text):
    assert is_junk_post(text)


@pytest.mark.parametrize(
    "text", ["my hackatime test fails", "how do I run a test", "", None, "help"]
)
def test_genuine(text):
    assert not is_junk_post(text)
