from nephthys.utils.scrub import scrub


def test_scrubs_identifying_text():
    out = scrub(
        "hi <@U0BSX1DUW66> mail me at al@gmail.com or see https://x.com/p1793346445511479 "
        "<https://hackclub.slack.com/archives/C1/p1|link> code 506e2971336fa1f6 on 12345"
    )
    for leaked in ("u0bsx", "gmail", "1793346", "506e29", "12345", "hackclub"):
        assert leaked not in out


def test_keeps_the_question():
    assert scrub("How do I set up Hackatime?") == "how do i set up hackatime?"
