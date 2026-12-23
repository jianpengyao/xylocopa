"""The cards in a chat as text, for agents and MCP clients, which can't see them.

Standard library only: mcp_server.py runs on whatever python3 the agent has.
"""

from __future__ import annotations

import time


def ago(stamp: float) -> str:
    seconds = time.time() - stamp
    for length, unit in ((86_400, "d"), (3_600, "h"), (60, "min")):
        if seconds >= length:
            return f"{seconds // length:.0f} {unit} ago"
    return "just now"


def listed(review: dict, date=ago) -> list[str]:
    """What an approval card lists (outside_changes.review): each reason with
    what would be deleted for it. `date` turns the last change into text."""
    lines = []
    for group in review.get("groups") or []:
        lines.append(group["reason"] + (f" ({group['total'] or 'one item'})" if group["targets"] else ""))
        for target in group["targets"]:
            what = f"{target['size']}, last changed {date(target['changed'])}" if "size" in target else target.get("note")
            lines.append(f"  {target['path']}" + (f": {what}" if what else ""))
        if group["more"]:
            lines.append(f"  and {group['more']:,} more")
    return lines


def card_lines(item: dict) -> list[str]:
    """One card: what it asks, what it lists, and the answer."""
    answer, review = item.get("answer"), item.get("review") or {}
    if answer and item.get("type") == "ask_user_question":
        return [f"[card] {answer}"]  # the questions are in there
    asked = (review.get("title") or item.get("summary")
             or " / ".join(q.get("question") or "" for q in item.get("questions") or []) or "waits for an answer")
    if item.get("left"):
        answer = f"{answer}, but still there: {', '.join(item['left'])}"
    return [f"[card] {asked}", *(f"  {line}" for line in listed(review)), f"  Answer: {answer or 'none yet'}"]
