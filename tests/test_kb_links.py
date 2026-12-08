import pytest
from pydantic import ValidationError

from knowledge.api import ApproveIn
from knowledge.api import EntryIn


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,hi",
        "ftp://x.test",
        "https://x.test/a b",
        "https://x.test/<b>",
    ],
)
def test_only_web_links_are_accepted(url):
    with pytest.raises(ValidationError):
        EntryIn(question="Q?", answer="A", url=url)


def test_web_links_are_accepted_and_null_clears_on_approve():
    assert (
        EntryIn(question="Q?", answer="A", url=" https://x.test/a?b=1 ").url
        == "https://x.test/a?b=1"
    )
    assert ApproveIn(url=None).model_dump(exclude_unset=True) == {"url": None}
