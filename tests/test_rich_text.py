from nephthys.utils.rich_text import mrkdwn_to_rich_text
from nephthys.utils.rich_text import rich_text_to_mrkdwn


def test_picked_channel_and_styles():
    value = {
        "type": "rich_text",
        "elements": [
            {
                "type": "rich_text_section",
                "elements": [
                    {"type": "text", "text": "Ask in "},
                    {"type": "channel", "channel_id": "C0B3NSQCPQ9"},
                    {"type": "text", "text": " and read the ", "style": {"bold": True}},
                    {"type": "link", "url": "https://hackclub.com", "text": "FAQ"},
                    {"type": "text", "text": " :wave: a<b\n"},
                ],
            },
            {
                "type": "rich_text_list",
                "style": "bullet",
                "elements": [
                    {
                        "type": "rich_text_section",
                        "elements": [{"type": "text", "text": "one"}],
                    },
                    {
                        "type": "rich_text_section",
                        "elements": [{"type": "text", "text": "two"}],
                    },
                ],
            },
        ],
    }
    assert rich_text_to_mrkdwn(value) == (
        "Ask in <#C0B3NSQCPQ9> *and read the* <https://hackclub.com|FAQ> "
        ":wave: a&lt;b\n• one\n• two"
    )


def test_broadcast_survives_for_the_guard():
    value = {
        "type": "rich_text",
        "elements": [
            {
                "type": "rich_text_section",
                "elements": [{"type": "broadcast", "range": "channel"}],
            }
        ],
    }
    assert rich_text_to_mrkdwn(value) == "<!channel>"


def test_round_trip_keeps_links_and_channels():
    text = "see <#C123|help> or <@U1> <https://a.b|x> a &amp; b"
    assert rich_text_to_mrkdwn(mrkdwn_to_rich_text(text)) == (
        "see <#C123> or <@U1> <https://a.b|x> a &amp; b"
    )
