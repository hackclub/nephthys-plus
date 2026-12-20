import pytest

from nephthys.utils.title import clean_title


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Reset Hackatime API key", "Reset Hackatime API key"),
        ("<think>user is Jo, born 2010</think>\n\nVerify identity", "Verify identity"),
        ("user is Jo, born 2010</think>Verify identity", "Verify identity"),
        ("<thinking>a</thinking><thinking>b</thinking> Title", "Title"),
        ("<think>only thoughts</think>", None),
        (
            "Kart tier\n\nWait, shorten it.\n\nWhich tier for karts?",
            "Which tier for karts?",
        ),
        ("Change email to jo.b+x@mail.co.uk", "Change email to [email]"),
        (None, None),
    ],
)
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected
