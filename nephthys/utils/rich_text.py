import html
import re

_STYLES = (("code", "`"), ("bold", "*"), ("italic", "_"), ("strike", "~"))
_TOKEN = re.compile(
    r"<#(?P<channel>C\w+)(?:\|[^>]*)?>"
    r"|<@(?P<user>[UW]\w+)(?:\|[^>]*)?>"
    r"|<!subteam\^(?P<usergroup>\w+)(?:\|[^>]*)?>"
    r"|<(?P<url>(?:https?|mailto):[^|>]+)(?:\|(?P<label>[^>]*))?>"
)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _styled(text: str, style: dict) -> str:
    core = text.strip(" ")
    if not core:
        return text
    lead = text[: len(text) - len(text.lstrip(" "))]
    trail = text[len(text.rstrip(" ")) :]
    for name, mark in _STYLES:
        if style.get(name):
            core = f"{mark}{core}{mark}"
    return f"{lead}{core}{trail}"


def _element(el: dict) -> str:
    kind = el.get("type")
    if kind == "text":
        return _styled(_escape(el.get("text", "")), el.get("style") or {})
    if kind == "link":
        url = el.get("url", "")
        label = el.get("text")
        out = f"<{url}|{_escape(label)}>" if label else f"<{url}>"
        return _styled(out, el.get("style") or {})
    if kind == "channel":
        return f"<#{el['channel_id']}>"
    if kind == "user":
        return f"<@{el['user_id']}>"
    if kind == "usergroup":
        return f"<!subteam^{el['usergroup_id']}>"
    if kind == "broadcast":
        return f"<!{el.get('range', 'channel')}>"
    if kind == "emoji":
        return f":{el['name']}:"
    return ""


def _section(block: dict) -> str:
    return "".join(_element(el) for el in block.get("elements", []))


def _block(block: dict) -> str:
    kind = block.get("type")
    if kind == "rich_text_list":
        ordered = block.get("style") == "ordered"
        indent = "  " * block.get("indent", 0)
        return "\n".join(
            f"{indent}{f'{i}. ' if ordered else '• '}{_section(item)}"
            for i, item in enumerate(block.get("elements", []), 1)
        )
    if kind == "rich_text_quote":
        return "> " + _section(block).replace("\n", "\n> ")
    if kind == "rich_text_preformatted":
        return f"```\n{_section(block)}\n```"
    return _section(block)


def rich_text_to_mrkdwn(value: dict | None) -> str:
    out = ""
    for block in (value or {}).get("elements", []):
        text = _block(block)
        if out and not out.endswith("\n"):
            out += "\n"
        out += text
    return out.strip()


def mrkdwn_to_rich_text(text: str) -> dict:
    elements: list[dict] = []

    def add_text(chunk: str):
        if chunk:
            elements.append({"type": "text", "text": html.unescape(chunk)})

    pos = 0
    for match in _TOKEN.finditer(text):
        add_text(text[pos : match.start()])
        if match["channel"]:
            elements.append({"type": "channel", "channel_id": match["channel"]})
        elif match["user"]:
            elements.append({"type": "user", "user_id": match["user"]})
        elif match["usergroup"]:
            elements.append({"type": "usergroup", "usergroup_id": match["usergroup"]})
        else:
            link = {"type": "link", "url": match["url"]}
            if match["label"]:
                link["text"] = html.unescape(match["label"])
            elements.append(link)
        pos = match.end()
    add_text(text[pos:])
    return {
        "type": "rich_text",
        "elements": [{"type": "rich_text_section", "elements": elements}],
    }
