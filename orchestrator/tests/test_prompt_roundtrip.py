"""What Xylocopa puts around a first message is taken off again when the message
comes back from Claude's session file. If not, the chat shows the message twice,
the second time with the whole prompt, and the first one never counts as delivered.

Old sessions keep the old texts forever, so both forms have to work."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent_dispatcher import AgentDispatcher
from content_matcher import ContentMatcher
from jsonl_parser import is_wrapped_prompt, parse_session_turns_from_lines
from models import Message, Task

INSIGHT = "[2026-12-01] The cache key is the file path"
BODY = "Fix the login page"
FEEDBACK = "User feedback: still broken on phones"

# Up to v0.21.0
OLD_WRAPPER = """\
You are working in project: demo
Project path: /p/demo

First read the project's CLAUDE.md to understand project conventions.
Do NOT write to memory files (.claude/memory/, MEMORY.md) or modify CLAUDE.md.

{}

If you make code changes, commit with message format: [scope] short description"""
OLD_START = """

## Before You Start
- **Explore first** — read relevant files, trace the full code flow, understand the architecture before writing any code
- Review these relevant past insights and lessons (avoid repeating past mistakes):
- [2026-12-01] The cache key is the file path

## Guidelines
- Commit all changes with descriptive messages
- Leave a summary of what was done as your final message"""
OLD_TRIED = """

## What Was Tried (attempt #1)
- changed the CSS"""
OLD_INSTRUCTIONS = """

## Instructions for This Attempt
This is attempt #2. Your primary goal is the user feedback above."""
OLD_FOCUS = """

## Your Focus (attempt #2)
The user reviewed the previous attempt and provided this feedback. This is your PRIMARY objective — address these points:
User feedback: still broken on phones"""
OLD_ORIGINAL = f"""

## Original Task (Background Context)
{BODY}"""

OLD = {
    "first": f"# Task: Login\n\n{BODY}{OLD_START}",
    "first, title only": f"# Task: {BODY}{OLD_START}",
    "retry": f"# Task: Login{OLD_FOCUS}{OLD_TRIED}{OLD_ORIGINAL}{OLD_INSTRUCTIONS}{OLD_START}",
    "retry, title only": f"# Task: {BODY}{OLD_FOCUS}{OLD_TRIED}{OLD_INSTRUCTIONS}{OLD_START}",
    "retry without feedback": f"# Task: Login{OLD_TRIED}{OLD_ORIGINAL}{OLD_INSTRUCTIONS}{OLD_START}",
}
NEW = {
    "first": dict(title="Login", description=BODY),
    "first, title only": dict(title=BODY),
    "retry": dict(title="Login", description=BODY, attempt_number=2, retry_context=FEEDBACK),
    "retry, title only": dict(title=BODY, attempt_number=2, retry_context=FEEDBACK),
    "retry without feedback": dict(title="Login", description=BODY, attempt_number=2),
    "retry after a failure": dict(title="Login", description=BODY, attempt_number=2, retry_context="It ran out of memory"),
    "its own headings": dict(title="Login", description=BODY + "\n\n## Guidelines\nbe quick\n\n## Instructions\nnone"),
}


def _wrap(text, insights=()):
    project = SimpleNamespace(display_name="demo", path="/p/demo")
    return AgentDispatcher(MagicMock())._build_agent_prompt(None, project, text, insights_list=list(insights))


def _task_prompt(summary=None, **fields):
    task = Task(**{"attempt_number": 1, "agent_summary": summary, **fields})
    text, _ = AgentDispatcher(MagicMock())._build_task_prompt(
        task, insights_list=[INSIGHT], previous_agent_id="a1" if task.attempt_number > 1 else None)
    return _wrap(text)


def _comes_back(prompt):
    """The user turn that the parser makes of it. Claude Code marks it as pasted."""
    pasted = f'\n\n<pasted_content id="9671">\n{prompt}\n</pasted_content id="9671">\n'
    [turn] = parse_session_turns_from_lines([json.dumps(
        {"type": "user", "uuid": "u1", "message": {"role": "user", "content": pasted}})])
    return turn[1]


@pytest.mark.parametrize("prompt, shown", [
    *(pytest.param(OLD_WRAPPER.format(text), BODY, id=f"old {name}") for name, text in OLD.items()),
    *(pytest.param(_task_prompt(**fields), fields.get("description") or fields["title"], id=f"new {name}")
      for name, fields in NEW.items()),
])
def test_task_prompt_belongs_to_the_message_of_the_task(prompt, shown):
    assert is_wrapped_prompt(prompt)
    turn = _comes_back(prompt)
    assert turn.startswith("# Task:") and "commit with message format" not in turn
    sent = Message(content=shown, source="task")
    assert ContentMatcher.match(turn, [sent])[0] is sent


@pytest.mark.parametrize("prompt", [
    OLD_WRAPPER.format(BODY),
    _wrap(BODY),
    _wrap(BODY, [INSIGHT]),
])
def test_wrapper_is_taken_off(prompt):
    assert is_wrapped_prompt(prompt)
    assert _comes_back(prompt) == BODY


def test_another_message_is_not_taken_for_the_task():
    turn = _comes_back(_task_prompt(title="Login", description=BODY))
    typed = Message(content="login", source="web")
    assert ContentMatcher.match(turn, [typed]) == (None, "none")
