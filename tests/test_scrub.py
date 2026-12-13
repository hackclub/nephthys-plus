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


def test_real_words_are_never_rewritten():
    from nephthys.utils.scrub import correct_typos

    # What the classifier test thread showed on Dec 9: each of these is a real
    # word that sits one or two edits from a word the model knows
    words = ["niche", "prove", "relating", "respond", "payments", "classifier"]
    assert correct_typos("nice", words) == "nice"
    assert correct_typos("let me actually probe it", words) == (
        "let me actually probe it"
    )
    assert correct_typos("a local classifier replacing jev", words) == (
        "a local classifier replacing jev"
    )
    assert correct_typos("it responds a bit after", words) == (
        "it responds a bit after"
    )
    assert correct_typos("help with my grant payment", words) == (
        "help with my grant payment"
    )
    # Misspellings in the same messages are still fixed
    assert correct_typos("a local classifer", words) == "a local classifier"
    assert correct_typos("i quite like it, benned", ["banned"]) == (
        "i quite like it, banned"
    )


def test_dictionary_can_be_swapped():
    from nephthys.utils.scrub import correct_typos

    assert correct_typos("nice", ["niche"], dictionary=()) == "niche"
    assert correct_typos("nice", ["niche"], dictionary={"nice"}) == "nice"
