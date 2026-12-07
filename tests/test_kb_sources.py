from knowledge.parse import QA
from knowledge.store import diff_source


def row(id, anchor, question, answer, url=None, status="approved"):
    return {
        "id": id,
        "anchor": anchor,
        "question": question,
        "answer": answer,
        "url": url,
        "status": status,
    }


EXISTING = {
    "a": row(1, "a", "Question A?", "Answer A"),
    "b": row(2, "b", "Question B?", "Answer B"),
    "c": row(3, "c", "Question C?", "Answer C"),
    "old": row(4, "old", "Old?", "Gone already", status="archived"),
}


def test_new_source_creates_everything():
    qas = [QA("Q?", "A", "q")]
    diff = diff_source({}, qas)
    assert diff.created == qas and diff.updated == [] and diff.archived == []
    assert diff.reembed({}) == qas


def test_unchanged_entries_are_left_alone():
    qas = [QA("Question A?", "Answer A", "a")]
    diff = diff_source(EXISTING, qas)
    assert diff.created == [] and diff.updated == []
    assert [r["id"] for r in diff.archived] == [2, 3]  # not the archived one


def test_changes_are_sorted_out():
    qas = [
        QA("Question A?", "A new answer", "a"),  # text changed
        QA("Question B?", "Answer B", "b", url="https://x.test"),  # link only
        QA("Old?", "Back again", "old"),  # was archived
        QA("Brand new?", "Yes", "new"),
    ]
    diff = diff_source(EXISTING, qas)
    assert [qa.anchor for qa in diff.created] == ["new"]
    assert [qa.anchor for qa in diff.updated] == ["a", "b", "old"]
    assert [r["id"] for r in diff.archived] == [3]
    # a link change doesn't need new embeddings
    assert [qa.anchor for qa in diff.reembed(EXISTING)] == ["new", "a", "old"]
