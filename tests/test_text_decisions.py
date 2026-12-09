import json

from nephthys.utils.ai import ChoiceQuestion
from nephthys.utils.ai import parse_text_answers


def _question(*criteria: str) -> ChoiceQuestion:
    return {
        "type": "choice",
        "instructions": "pick one",
        "criteria": {c: None for c in criteria},
    }


QUESTIONS = {
    "faq": _question("How do I ship?", "none"),
    "event": _question("a", "none"),
}


def test_well_formed_reply():
    reply = json.dumps(
        {
            "faq": {"choice": "How do I ship?", "confidence": 0.9},
            "event": {"choice": "none", "confidence": 0.7},
        }
    )
    assert parse_text_answers(reply, QUESTIONS) == {
        "faq": {"type": "choice", "choice": "How do I ship?", "confidence": 0.9},
        "event": {"type": "choice", "choice": "none", "confidence": 0.7},
    }


def test_single_question_answered_directly():
    # The "string indices must be integers" crash: the model skipped the
    # per-question wrapper, so "choice" and "confidence" were the keys
    questions = {"faq": _question("How do I ship?", "none")}
    reply = json.dumps({"choice": "How do I ship?", "confidence": 0.8})
    assert parse_text_answers(reply, questions) == {
        "faq": {"type": "choice", "choice": "How do I ship?", "confidence": 0.8}
    }


def test_bare_string_has_no_confidence():
    questions = {"faq": _question("How do I ship?", "none")}
    answers = parse_text_answers(json.dumps({"faq": "none"}), questions)
    assert answers == {"faq": {"type": "choice", "choice": "none"}}


def test_wrapped_in_answers():
    reply = json.dumps({"answers": {"faq": {"choice": "none", "confidence": 1}}})
    assert (
        parse_text_answers(reply, {"faq": QUESTIONS["faq"]})["faq"]["choice"] == "none"
    )


def test_invalid_pieces_are_dropped_not_fatal():
    reply = json.dumps(
        {
            "faq": {"choice": "made up", "confidence": 0.9},
            "event": {"choice": "a", "confidence": 7},
        }
    )
    assert parse_text_answers(reply, QUESTIONS) == {
        "event": {"type": "choice", "choice": "a", "confidence": 1.0}
    }


def test_garbage_gives_no_answers():
    for reply in ("not json", "[]", "null", '"none"', "{}"):
        assert parse_text_answers(reply, QUESTIONS) == {}
