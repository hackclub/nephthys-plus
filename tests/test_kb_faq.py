import asyncio

from nephthys.utils import faq
from nephthys.utils.env import env
from nephthys.utils.faq import faq_suggestion_text
from nephthys.utils.faq import FaqEntry


def test_canvas_entry_links_its_section():
    entry = FaqEntry(
        section_id="temp:C:abc", question="How do I ship?", answer="Press Ship."
    )
    text = faq_suggestion_text(entry)
    assert f"{env.transcript.faq_link}?focus_section_id=temp:C:abc" in text
    assert "*How do I ship?*" in text


def test_kb_entry_with_link_uses_it():
    entry = FaqEntry(
        section_id="kb:4",
        question="Can I use <AI>?",
        answer="Yes.",
        from_kb=True,
        url="https://docs.test/ai|x>",
    )
    text = faq_suggestion_text(entry)
    assert "<https://docs.test/ai%7Cx%3E|*Can I use &lt;AI&gt;?*>" in text


def test_kb_entry_without_link_quotes_the_answer_escaped():
    entry = FaqEntry(
        section_id="kb:5",
        question="Is there pizza {answer}?",
        answer="Yes <!channel>\nevery Friday",
        from_kb=True,
    )
    text = faq_suggestion_text(entry)
    assert "<!channel>" not in text
    assert "*Is there pizza {answer}?*" in text
    assert "> Yes &lt;!channel&gt;\n> every Friday" in text


def test_kb_entry_linking_a_ticket_quotes_the_answer():
    entry = FaqEntry(
        section_id="kb:6",
        question="Are there bass grants?",
        answer="Not right now.",
        from_kb=True,
        url="https://hackclub.slack.com/archives/C1/p1?thread_ts=1&cid=C1",
    )
    text = faq_suggestion_text(entry)
    assert "> Not right now." in text
    assert "/archives/" not in text


def test_kb_candidates_keeps_public_unique_questions(monkeypatch):
    async def fake_search(slack_id, space, query, k=8):
        assert slack_id is None
        return [
            {
                "id": 1,
                "question": "How do I ship?",
                "answer": "a",
                "url": "https://x.test/1",
                "visibility": "public",
            },
            {
                "id": 2,
                "question": "Staff code?",
                "answer": "b",
                "url": None,
                "visibility": "internal",
            },
            {
                "id": 3,
                "question": "how do i ship? ",
                "answer": "c",
                "url": None,
                "visibility": "public",
            },
            {
                "id": 4,
                "question": "When are payouts?",
                "answer": "d",
                "url": None,
                "visibility": "public",
            },
        ]

    monkeypatch.setattr(env, "sharp", True)
    monkeypatch.setattr(env, "kb_url", "http://kb.test")
    monkeypatch.setattr(env, "kb_api_key", "kb_x")
    monkeypatch.setattr(env, "kb_space", "flavortown")
    monkeypatch.setattr(faq.kb, "search", fake_search)
    got = asyncio.run(faq.kb_candidates("ship?"))
    assert got is not None
    assert [(e.section_id, e.url) for e in got] == [
        ("kb:1", "https://x.test/1"),
        ("kb:4", None),
    ]
    assert all(e.from_kb for e in got)


def test_kb_candidates_none_when_kb_fails(monkeypatch):
    async def failing(*a, **k):
        raise faq.kb.KBError(503, "unreachable")

    monkeypatch.setattr(env, "sharp", True)
    monkeypatch.setattr(env, "kb_url", "http://kb.test")
    monkeypatch.setattr(env, "kb_api_key", "kb_x")
    monkeypatch.setattr(env, "kb_space", "flavortown")
    monkeypatch.setattr(faq.kb, "search", failing)
    assert asyncio.run(faq.kb_candidates("anything")) is None


def test_kb_candidates_none_when_kb_off(monkeypatch):
    monkeypatch.setattr(env, "kb_url", None)
    assert asyncio.run(faq.kb_candidates("anything")) is None
