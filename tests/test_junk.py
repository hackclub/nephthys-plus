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


@pytest.mark.parametrize(
    "text",
    [
        "asdfghjkl",
        "aaaaaaaaa",
        "qwrtpsdfg",
        "asdf",
        "hjkl jkl",
        "lkjhgf",
        "xcvbn",
        "zzzz",
        "sdkjfhskdjfh asdkjh",
        "BUY NOW free robux click here",
        "earn $500 a day, dm me for details",
        "make money with crypto",
    ],
)
def test_spam_and_gibberish(text):
    assert is_junk_post(text)


@pytest.mark.parametrize(
    "text",
    [
        "how do i submit my project",
        "hackatime shows 0 hours",
        "what is a sprig",
        "wdym by crypto in the faq",
        "hmm",
        "ok",
        "lol help",
        "css grid broken",
        "why wont npm run",
    ],
)
def test_real_questions_kept(text):
    assert not is_junk_post(text)
