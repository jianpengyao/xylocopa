"""Cards as text (card_text.py), as they appear in the sessions that MCP clients read."""

import json
import time

import mcp_server
from card_text import card_lines

QUESTIONS = [{"question": "Which plan?", "options": []}, {"question": "Push after?", "options": []}]
REVIEW = {"title": "Delete 3 items?", "groups": [
    {"reason": "caches", "total": "2 items in ~/runs, 1 file, 2.0 KB", "more": 0, "targets": [
        {"path": "a", "size": "1 file, 2.0 KB", "changed": time.time() - 3 * 86_400},
        {"path": "b", "note": "doesn't exist"}]},
    {"reason": "old logs", "total": "", "more": 7, "targets": [{"path": "nas:/x", "note": "on another machine"}]},
    {"reason": "and a script", "total": "", "more": 0, "targets": []},
]}


def test_approval_card():
    card = {"type": "permission_prompt", "review": REVIEW, "answer": None}
    assert card_lines(card) == [
        "[card] Delete 3 items?",
        "  caches (2 items in ~/runs, 1 file, 2.0 KB)",
        "    a: 1 file, 2.0 KB, last changed 3 d ago",
        "    b: doesn't exist",
        "  old logs (one item)",
        "    nas:/x: on another machine",
        "    and 7 more",
        "  and a script",
        "  Answer: none yet",
    ]
    assert card_lines({**card, "answer": "Allow", "done": False, "left": ["~/runs/a"]})[-1] == (
        "  Answer: Allow, but still there: ~/runs/a")


def test_other_cards():
    assert card_lines({"type": "ask_user_question", "questions": QUESTIONS, "answer": None}) == [
        "[card] Which plan? / Push after?", "  Answer: none yet"]
    assert card_lines({"type": "ask_user_question", "questions": QUESTIONS, "answer": '"Which plan?"="A"'}) == [
        '[card] "Which plan?"="A"']
    assert card_lines({"type": "permission_prompt", "summary": "Edits in ~/runs", "review": {}, "answer": "Allow"}) == [
        "[card] Edits in ~/runs", "  Answer: Allow"]


def test_cards_in_a_session(tmp_path):
    """The message of a card has no text of its own."""
    entries = [
        {"id": "1", "role": "AGENT", "content": "These can go.", "metadata": None},
        {"id": "2", "role": "AGENT", "content": "", "metadata": {"interactive": [
            {"type": "permission_prompt", "summary": "Delete a in ~/runs?", "answer": None}]}},
    ]
    (tmp_path / "a.jsonl").write_text("\n".join(map(json.dumps, entries)))
    text = mcp_server._read_from_display(str(tmp_path / "a.jsonl"), "agent", "demo", "s1", 10)
    assert "These can go." in text and "[card] Delete a in ~/runs?\n  Answer: none yet" in text
