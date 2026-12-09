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


def test_typos_are_fixed_to_known_words():
    from nephthys.utils.scrub import correct_typos

    words = ["fraud", "hackatime", "project"]
    assert correct_typos("i did not frfaud", words) == "i did not fraud"
    assert correct_typos("my hackatiem broke", words) == "my hackatime broke"
    # unknown but real words are left alone
    assert correct_typos("stardance help", words) == "stardance help"


def test_swapped_letters_and_longer_words():
    from nephthys.utils.scrub import correct_typos

    words = ["shipwrights", "fraud", "stardance"]
    assert correct_typos("a shiprwights review", words) == "a shipwrights review"
    assert correct_typos("my shipwrghts", words) == "my shipwrights"
    assert correct_typos("stardence", words) == "stardance"
    assert correct_typos("quit", ["quite"]) == "quit"
