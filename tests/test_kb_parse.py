from knowledge.auth import hash_key
from knowledge.auth import key_hint
from knowledge.auth import new_key
from knowledge.parse import content_hash
from knowledge.parse import parse_markdown
from knowledge.parse import QA
from knowledge.parse import slugify
from knowledge.parse import unique_anchors
from knowledge.search import rrf


def test_headings_become_questions():
    qas = parse_markdown(
        "# How do I get stickers?\nFill in the form.\n\nIt takes a week.\n"
        "## When does it end?\nAugust 31st."
    )
    assert [qa.question for qa in qas] == [
        "How do I get stickers?",
        "When does it end?",
    ]
    assert qas[0].answer == "Fill in the form.\n\nIt takes a week."
    assert qas[0].anchor == "how-do-i-get-stickers"


def test_nested_bullets_become_questions():
    qas = parse_markdown(
        "# Shipping\n"
        "- How long does shipping take?\n"
        "  - About two weeks\n"
        "  - Longer outside the US\n"
        "- A bullet with no answer\n"
        "- Can I change my address?\n"
        "  - Yes, until it ships\n"
    )
    assert [qa.question for qa in qas] == [
        "How long does shipping take?",
        "Can I change my address?",
    ]
    assert qas[0].answer == "- About two weeks\n- Longer outside the US"


def test_heading_without_body_is_skipped():
    qas = parse_markdown("# General\n## Is it free?\nYes.")
    assert [qa.question for qa in qas] == ["Is it free?"]


def test_hash_lines_in_code_fences_are_not_headings():
    qas = parse_markdown("# How do I run it?\n```\n# not a heading\nrun\n```")
    assert len(qas) == 1
    assert "# not a heading" in qas[0].answer


def test_repeated_questions_get_unique_anchors():
    assert unique_anchors(["a", "b", "a", "a"]) == ["a", "b", "a-2", "a-3"]
    qas = parse_markdown("# Same?\nOne\n# Same?\nTwo")
    assert [qa.anchor for qa in qas] == ["same", "same-2"]


def test_slugify():
    assert slugify("What's the deadline?!") == "what-s-the-deadline"
    assert slugify("???") == "entry"


def test_content_hash_tracks_changes():
    a = [QA("Q", "A", "q")]
    assert content_hash(a, "t", None) == content_hash(list(a), "t", None)
    assert content_hash(a, "t", None) != content_hash([QA("Q", "B", "q")], "t", None)
    assert content_hash(a, "t", None) != content_hash(a, "other", None)


def test_rrf_rewards_agreement():
    scores = rrf([[1, 2, 3], [2, 4]])
    assert max(scores, key=lambda i: scores[i]) == 2
    assert set(scores) == {1, 2, 3, 4}


def test_keys():
    key = new_key()
    assert key.startswith("kb_") and len(key) > 40
    assert hash_key(key) == hash_key(key) != hash_key(new_key())
    assert key_hint(key).startswith("kb_") and key not in key_hint(key)
