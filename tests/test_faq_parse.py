from nephthys.utils.faq import parse_faq_canvas


def test_bullet_question_with_answer():
    html = '<ul><li id="a">How do I X?</li><ul><li>Do Y</li></ul></ul>'
    entries = parse_faq_canvas(html)
    assert [e.question for e in entries] == ["How do I X?"]
    assert "Do Y" in entries[0].answer
