from nephthys.utils.faq import defuse_mentions


def test_mentions_are_defused():
    for text in ("ask @helpers", "@channel look", "(@here)", ">@team"):
        assert "@​" in defuse_mentions(text), text


def test_emails_urls_and_channels_are_left_alone():
    for text in ("mail a.b@example.com", "https://x.test/@someone", "#nephthys-sharp"):
        assert defuse_mentions(text) == text
