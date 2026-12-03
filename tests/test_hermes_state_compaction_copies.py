"""``without_compaction_copies``: a compaction's copies are listed once, and
nothing genuine is lost or breaks the read."""

from hermes_state import without_compaction_copies


def _row(i, role, content):
    return {"id": i, "role": role, "content": content, "timestamp": float(i)}


def _texts(rows):
    return [r["content"] for r in rows if "content" in r]


def test_a_copied_opening_with_repeated_replies_is_dropped():
    opening = [_row(1, "user", "A"), _row(2, "assistant", "Done"),
               _row(3, "user", "B"), _row(4, "assistant", "Done")]
    copies = [_row(5 + i, r["role"], r["content"]) for i, r in enumerate(opening)]
    raw = [*opening, *copies, {"summary": True}, _row(9, "user", "C")]
    assert _texts(without_compaction_copies(raw)) == ["A", "Done", "B", "Done", "C"]


def test_a_repeated_call_after_a_summary_keeps_the_conversation():
    raw = [
        _row(1, "user", "A"), {"calls": {"call_1"}}, _row(2, "assistant", "Done"),
        _row(3, "user", "B"), _row(4, "assistant", "Done"),
        {"summary": True},
        {"calls": {"call_1"}},
        _row(5, "assistant", "C"),
    ]
    assert _texts(without_compaction_copies(raw)) == ["A", "Done", "B", "Done", "C"]
