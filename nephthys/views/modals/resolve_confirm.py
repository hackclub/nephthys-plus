def get_resolve_confirm_modal(ts: str) -> dict:
    return {
        "type": "modal",
        "callback_id": "resolve_confirm",
        "private_metadata": ts,  # carries the ticket through to submit
        "title": {"type": "plain_text", "text": "Resolve this thread?"},
        "submit": {"type": "plain_text", "text": "Resolve"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "This will mark the thread as resolved. You can re-open it later.",
                },
            },
            {
                "type": "input",
                "block_id": "dont_show",
                "optional": True,
                "label": {"type": "plain_text", "text": "Preferences"},
                "element": {
                    "type": "checkboxes",
                    "action_id": "dont_show",
                    "options": [
                        {
                            "text": {
                                "type": "plain_text",
                                "text": "Don't show this again",
                            },
                            "value": "skip",
                        }
                    ],
                },
            },
        ],
    }
