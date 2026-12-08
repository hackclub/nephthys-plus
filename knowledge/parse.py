# Turns a document into question/answer pairs.
#
# Two layouts are understood, and can be mixed in one document, matching how
# Nephthys reads FAQ canvases:
#
# - Bullets: a top-level bullet with bullets nested under it is a question, and
#   the nested bullets are its answer.
# - Sections: a heading is a question, and the text under it up to the next
#   heading is its answer. Only used for a section with no bullet questions.
import hashlib
import json
import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SLUG_JUNK = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class QA:
    question: str
    answer: str
    anchor: str
    url: str | None = None


def slugify(text: str, limit: int = 80) -> str:
    return _SLUG_JUNK.sub("-", text.lower()).strip("-")[:limit].strip("-") or "entry"


def unique_anchors(anchors: list[str]) -> list[str]:
    """Suffix repeats with -2, -3... so every anchor in a source is unique."""
    seen: dict[str, int] = {}
    out = []
    for anchor in anchors:
        n = seen.get(anchor, 0) + 1
        seen[anchor] = n
        out.append(anchor if n == 1 else f"{anchor}-{n}")
    return out


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _dedent(lines: list[str]) -> str:
    real = [line for line in lines if line.strip()]
    if not real:
        return ""
    cut = min(_indent(line) for line in real)
    return "\n".join(line[cut:].rstrip() for line in lines).strip()


def _bullet_questions(body: list[str]) -> list[tuple[str, str]]:
    """Top-level bullets that have something nested under them."""
    found = []
    i = 0
    while i < len(body):
        match = _BULLET.match(body[i])
        if not match or _indent(body[i]) > 0:
            i += 1
            continue
        question = match.group(2).strip()
        nested = []
        j = i + 1
        while j < len(body) and (not body[j].strip() or _indent(body[j]) > 0):
            nested.append(body[j])
            j += 1
        answer = _dedent(nested)
        if question and answer:
            found.append((question, answer))
        i = j
    return found


def _sections(text: str) -> list[tuple[str | None, list[str]]]:
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    in_fence = False
    for line in text.replace("\r\n", "\n").split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING.match(line)
        if heading:
            sections.append((heading.group(2).strip(), []))
        else:
            sections[-1][1].append(line)
    return sections


def parse_markdown(text: str) -> list[QA]:
    pairs: list[tuple[str, str]] = []
    for heading, body in _sections(text):
        bullets = _bullet_questions(body)
        if bullets:
            pairs.extend(bullets)
        elif heading:
            answer = _dedent(body)
            if answer:
                pairs.append((heading, answer))
    anchors = unique_anchors([slugify(q) for q, _ in pairs])
    return [QA(q, a, anchor) for (q, a), anchor in zip(pairs, anchors)]


def content_hash(qas: list[QA], title: str | None, url: str | None) -> str:
    """Changes whenever anything a search could return changes."""
    payload = {
        "title": title,
        "url": url,
        "entries": [[qa.anchor, qa.question, qa.answer, qa.url] for qa in qas],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
