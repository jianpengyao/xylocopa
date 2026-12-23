"""JSONL session parser — parse Claude Code session JSONL into conversation turns.

Extracted from agent_dispatcher.py for testability and clean module boundaries.
All functions here are pure (no DB, no WebSocket) — they only read JSONL and
transform data.

Public API:
    parse_session_turns          — read + parse a JSONL file
    parse_session_turns_from_lines — parse pre-read lines
    Transcript                   — the turns of a file that grows
    is_wrapped_prompt            — detect system-wrapped prompts
    merge_interactive_meta       — merge JSONL + web-UI interactive metadata
    strip_agent_preamble         — remove orchestrator preamble/postamble
    unwrap_pasted_content        — remove Claude Code's <pasted_content> paste wrapper
    format_tool_summary          — format tool_use as one-line markdown
    parse_xylocopa_marker        — legacy marker parsing (also accepts old agenthive marker)
    derive_selected_index        — derive selection from answer text
"""

import copy
import copy
import ctypes
import hashlib
import json
import logging
import re

from growing_file import GrowingFile
from skills import format_skill_summary, is_hidden_meta_entry, skill_turn_metadata
from utils import is_interrupt_message

logger = logging.getLogger("orchestrator.jsonl_parser")


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Marker prefixes — new code writes XYLOCOPA, parser also accepts the legacy
# agenthive prefix so old session JSONL files keep working unchanged.
XYLOCOPA_PROMPT_MARKER = "<!-- xylocopa-prompt"
AGENTHIVE_PROMPT_MARKER = "<!-- agenthive-prompt"  # legacy — still parsed for back-compat

# Preamble prefix used to detect system-wrapped prompts in JSONL content.
PREAMBLE_PREFIX = "You are working in project:"

# Opening line of the summary CC injects after a compaction.
_COMPACT_SUMMARY_PREFIX = "This session is being continued from a previous conversation"

_IMAGE_META_RE = re.compile(
    r"^\[Image: original \d+x\d+, displayed at \d+x\d+\."
)

_PREAMBLE_RE = re.compile(
    r"^(?:<!-- (?:xylocopa|agenthive)-prompt[^>]*-->\n)?"  # optional marker line (new or legacy)
    r"You are working in project: .+?\n"
    r"Project path: .+?\n\n"
    r"First read the project's CLAUDE\.md to understand project conventions\.\n"
    r"(?:Do NOT write to memory files[^\n]*\n)?"    # optional memory guard line
    r"(?:Relevant past insights[^\n]*\n(?:  - [^\n]*\n)*\n?)?"  # legacy insights position
    r"(?:## Recent conversation context[^\n]*\n(?:.*?\n)*?\n)?",  # optional history
    re.DOTALL,
)
_POSTAMBLE_RE = re.compile(
    r"(?:\n\n---\n"
    r"The following are past insights.*?)?"  # optional insights block
    r"\n\nIf you make code changes, commit with message format: \[scope\] short description$",
    re.DOTALL,
)

# Claude Code (2.1.28x, first seen in session JSONL on 2026-09-19) wraps a
# terminal paste before recording the user turn:
#
#     \n\n<pasted_content id="9671">\n{text}\n</pasted_content id="9671">\n
#
# The id is a per-process random token and the closing tag repeats it. Every
# message the orchestrator delivers through tmux send-keys is a paste from
# the CLI's point of view, so web/task prompts echo back wrapped. Left
# unwrapped they no longer content-match their SENT rows (ContentMatcher),
# the row never gets promoted, and a second source=cli bubble is created for
# every web message. Attributes on the closing tag are optional so the older
# bare ``<pasted_content>`` form unwraps too.
_PASTED_CONTENT_RE = re.compile(
    r"<pasted_content(?P<attrs>(?:\s[^>]*)?)>\n?"
    r"(?P<body>.*?)"
    r"\n?</pasted_content(?P=attrs)?>",
    re.DOTALL,
)

# Slash-command JSONL wrapper Claude Code emits when a `/cmd args` prompt is
# accepted; reduced to "/cmd args" so ContentMatcher's exact strategy matches
# it against the web row's literal user typing.
#
# Tag order has varied across CC versions: older releases emit
# <command-message> first, v2.1.140+ emits <command-name> first. We accept
# any order — three independent tag matches; require both name and message
# to be present (a stray <command-name>-only fragment must still be dropped
# so it falls to the skip-list below).
_CMD_NAME_TAG_RE = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_CMD_MSG_TAG_RE = re.compile(r"<command-message>(.*?)</command-message>", re.DOTALL)
_CMD_ARGS_TAG_RE = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)


def _parse_command_wrapper(stripped: str) -> tuple[str, str] | None:
    """Return ``(cmd_name, args)`` if ``stripped`` is a wrapped slash-command
    echo, else None. Order-agnostic; requires both name and message tags."""
    if not (stripped.startswith("<command-name>")
            or stripped.startswith("<command-message>")):
        return None
    m_name = _CMD_NAME_TAG_RE.search(stripped)
    m_msg = _CMD_MSG_TAG_RE.search(stripped)
    if not m_name or not m_msg:
        return None
    m_args = _CMD_ARGS_TAG_RE.search(stripped)
    return m_name.group(1).strip(), (m_args.group(1).strip() if m_args else "")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _short_path(path: str) -> str:
    """Shorten a file path for display (last 2 components)."""
    parts = path.rstrip("/").split("/")
    if len(parts) <= 2:
        return path
    return "/".join(parts[-2:])


def _is_image_metadata(text: str) -> bool:
    """Return True if text is CLI-generated image metadata (not user-facing)."""
    return bool(_IMAGE_META_RE.match(text.strip()))


# ---------------------------------------------------------------------------
# Interactive metadata helpers
# ---------------------------------------------------------------------------

def derive_selected_index(item: dict) -> None:
    """Derive selected_index and selected_indices from an interactive item's answer text.

    For ask_user_question, looks for "question"="label" with each question's options.
    Populates both selected_index (Q0, backward compat) and selected_indices (all Qs).
    For exit_plan_mode, uses keyword matching on the answer.
    """
    answer = item.get("answer")
    if not answer or not isinstance(answer, str):
        return
    # Skip dismissed/rejected answers — no valid selection to derive
    if (answer.startswith("The user doesn't want to proceed")
            or answer.startswith("User declined")
            or answer.startswith("Tool use rejected")):
        return
    if item.get("type") == "ask_user_question":
        sel_indices = item.get("selected_indices", {})
        for qi, q in enumerate(item.get("questions", [])):
            for oi, opt in enumerate(q.get("options", [])):
                if sel_indices.get(str(qi)) is None and f'"{q.get("question")}"="{opt.get("label")}"' in answer:
                    sel_indices[str(qi)] = oi
        if sel_indices:
            item["selected_indices"] = sel_indices
        # Backward compat: set selected_index from Q0
        if item.get("selected_index") is None and sel_indices.get("0") is not None:
            item["selected_index"] = sel_indices["0"]
    elif item.get("type") == "permission_prompt":
        if item.get("selected_index") is not None:
            return  # Already set
        # Simple exact-label match against question options
        questions = item.get("questions", [])
        if questions:
            options = questions[0].get("options", [])
            for oi, opt in enumerate(options):
                if opt.get("label", "").lower() == answer.lower().strip():
                    item["selected_index"] = oi
                    return
        # Keyword fallback
        a = answer.lower().strip()
        if a.startswith("yes") and "always" in a:
            item["selected_index"] = 1
        elif a.startswith("yes"):
            item["selected_index"] = 0
        elif a.startswith("no"):
            item["selected_index"] = 2
    elif item.get("type") == "exit_plan_mode":
        if item.get("selected_index") is not None:
            return  # Already set
        a = answer.lower().strip()
        # Dismissal / rejection — don't assign any index
        if (a.startswith("the user doesn't want to proceed")
                or a.startswith("user declined")
                or a.startswith("tool use rejected")):
            return
        # Exact label matching first (avoids keyword collision like "bypass manual")
        _PLAN_LABELS_LOWER = [
            "yes, bypass permissions",
            "yes, manual approval",
            "give feedback",
        ]
        for i, lbl in enumerate(_PLAN_LABELS_LOWER):
            if a == lbl:
                item["selected_index"] = i
                return
        # Keyword fallback for answers from Claude's tool_result (may differ in
        # wording). Its first line only: the plan itself may follow.
        a = a.split("\n", 1)[0]
        if "bypass" in a and "manual" not in a:
            item["selected_index"] = 0
        elif "manual" in a:
            item["selected_index"] = 1
        elif "feedback" in a or "type here" in a:
            item["selected_index"] = 2
        # else: leave selected_index unset — don't default to 0


def merge_interactive_meta(db_meta_json: str | None, new_meta: dict | None) -> str | None:
    """Merge interactive metadata, preserving web-set answers during sync.

    When the web UI answers an interactive prompt via /api/agents/{id}/answer,
    _patch_interactive_answer() immediately stores selected_index + answer in
    the DB.  The sync loop later re-parses the JSONL and may overwrite the
    metadata with a version where answer is still null (Claude hasn't written
    the tool_result yet).  This function prevents that regression by keeping
    the DB's selected_index/answer when the JSONL version has answer=null.

    If the JSONL version has a non-null answer, it takes precedence (it's the
    authoritative response from Claude's actual tool_result).

    Returns a JSON string.  Does NOT mutate *new_meta*.
    """
    if new_meta is None:
        return db_meta_json  # Nothing to merge — keep existing
    if not db_meta_json:
        return json.dumps(new_meta)  # No existing — use new

    try:
        db_meta = json.loads(db_meta_json)
    except (json.JSONDecodeError, TypeError):
        logger.debug("Failed to parse existing meta_json during merge")
        return json.dumps(new_meta)

    db_items = {
        item.get("tool_use_id"): item
        for item in db_meta.get("interactive", [])
        if item.get("tool_use_id")
    }
    if not db_items:
        return json.dumps(new_meta)

    # Work on a copy so the caller's parsed turns are not mutated
    merged = copy.deepcopy(new_meta)

    for item in merged.get("interactive", []):
        tid = item.get("tool_use_id", "")
        db_item = db_items.get(tid)
        if not db_item:
            continue
        # Preserve auto_approved from DB — JSONL never has this flag,
        # it's set by PostToolUse hook or sync based on agent config.
        if db_item.get("auto_approved") and not item.get("auto_approved"):
            item["auto_approved"] = True
        # JSONL answer is null but DB has a web-set answer → preserve it
        if item.get("answer") is None and db_item.get("answer") is not None:
            item["answer"] = db_item["answer"]
            if db_item.get("selected_index") is not None:
                item["selected_index"] = db_item["selected_index"]
            if db_item.get("selected_indices"):
                item["selected_indices"] = db_item["selected_indices"]
        # JSONL has a real answer → authoritative. Carry selected_index from
        # DB since CC's tool_result doesn't always include the numeric index.
        elif item.get("answer") is not None:
            if db_item.get("selected_index") is not None:
                item["selected_index"] = db_item["selected_index"]
            if db_item.get("selected_indices"):
                item["selected_indices"] = db_item["selected_indices"]

    return json.dumps(merged)


# ---------------------------------------------------------------------------
# Prompt detection and stripping
# ---------------------------------------------------------------------------

def parse_xylocopa_marker(text: str) -> dict | None:
    """Extract agent_id and msg_id from a xylocopa-prompt marker.

    Also accepts the legacy ``<!-- agenthive-prompt`` prefix so JSONL
    files written before the rename keep deduping correctly.

    Returns dict of attributes if marker found, None otherwise.
    Old-format markers (no attributes) return an empty dict.
    """
    head = text[:200]
    pos = head.find(XYLOCOPA_PROMPT_MARKER)
    if pos >= 0:
        prefix = XYLOCOPA_PROMPT_MARKER
    else:
        pos = head.find(AGENTHIVE_PROMPT_MARKER)
        if pos < 0:
            return None
        prefix = AGENTHIVE_PROMPT_MARKER
    end = text.find("-->", pos)
    if end < 0:
        return {}
    attrs_str = text[pos + len(prefix):end]
    attrs: dict[str, str] = {}
    for part in attrs_str.split():
        if "=" in part:
            k, _, v = part.partition("=")
            attrs[k] = v
    return attrs


# Legacy alias — pre-rename code/tests import this name
parse_agenthive_marker = parse_xylocopa_marker


def unwrap_pasted_content(content: str) -> str:
    """Strip Claude Code's ``<pasted_content id=…>…</pasted_content id=…>``
    paste wrapper(s), returning the pasted text itself.

    Applies to every block in the message (a CLI user can paste several
    times into one prompt). Returns ``content`` unchanged when no wrapper
    is present, so callers can cheaply detect whether anything happened.
    """
    if not content or "<pasted_content" not in content:
        return content
    unwrapped = _PASTED_CONTENT_RE.sub(lambda m: m.group("body"), content)
    return unwrapped.strip() if unwrapped != content else content


def is_wrapped_prompt(content: str) -> bool:
    """Check if content is a system-wrapped prompt from _build_agent_prompt
    or _build_task_prompt.

    Detects:
    - Agent preamble: ``You are working in project:``
    - Marker: ``<!-- xylocopa-prompt`` (or legacy ``<!-- agenthive-prompt``)
    - Task prompt header: ``# Task:`` (remains after strip_agent_preamble)
    """
    head = unwrap_pasted_content(content)[:80]
    return (
        PREAMBLE_PREFIX in head
        or XYLOCOPA_PROMPT_MARKER in head
        or AGENTHIVE_PROMPT_MARKER in head
        or head.startswith("# Task:")
    )


def strip_agent_preamble(content: str) -> str:
    """Strip orchestrator-injected preamble/postamble from user messages.

    Unwraps Claude Code's ``<pasted_content>`` paste wrapper first — since
    CC 2.1.28x the whole orchestrator prompt arrives inside it, so the
    preamble regex would otherwise never anchor at the start of the text.
    """
    content = unwrap_pasted_content(content)
    text = _PREAMBLE_RE.sub("", content)
    text = _POSTAMBLE_RE.sub("", text)
    return text.strip() if text != content else content


# ---------------------------------------------------------------------------
# Tool summary formatting
# ---------------------------------------------------------------------------

def format_tool_summary(name: str, input_data: dict) -> str | None:
    """Format a tool call as a brief one-line markdown summary."""
    if name == "Skill":
        return format_skill_summary(input_data)
    # The model may have sent null or a number.
    input_data = {key: "" if value is None else str(value) for key, value in input_data.items()}
    if name == "Bash":
        desc = input_data.get("description", "")
        if not desc:
            cmd = input_data.get("command", "")
            desc = cmd.split("\n")[0]
            if len(desc) > 60:
                desc = desc[:57] + "..."
        return f"> `Bash` {desc}"
    if name in ("Read", "Edit", "Write"):
        path = input_data.get("file_path", "")
        # Keep full path for media files so the frontend can preview them
        if path.lower().endswith(
            (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
             ".mp4", ".webm", ".mov", ".csv")
        ):
            return f"> `{name}` {path}"
        return f"> `{name}` {_short_path(path)}"
    if name == "Grep":
        pat = input_data.get("pattern", "")
        if len(pat) > 40:
            pat = pat[:37] + "..."
        return f'> `Grep` "{pat}"'
    if name == "Glob":
        return f"> `Glob` {input_data.get('pattern', '')}"
    if name == "Task":
        return f"> `Task` {input_data.get('description', '')}"
    # Skip noisy internal tools
    if name in ("ToolSearch",):
        return None
    return f"> `{name}`"


def _well_formed_questions(questions) -> list[dict]:
    """The questions of an AskUserQuestion call that a card can show."""
    if not isinstance(questions, list):
        return []
    return [q for q in questions if isinstance(q, dict) and isinstance(q.get("question"), str)]


# ---------------------------------------------------------------------------
# JSONL session parsing
# ---------------------------------------------------------------------------

# glibc keeps the memory of a big file's lines for later, a few hundred MB per
# file. With several long sessions the backend held 1-2 GB that nothing used.
# Giving it back takes about 50 ms next to a parse of 1-2 s, and is not worth
# it after small files.
_TRIM_ABOVE = 30 * 1024 * 1024


def _give_memory_back():
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (AttributeError, OSError, TypeError):
        pass  # not glibc: macOS, Alpine, Windows


def parse_session_turns(
    jsonl_path: str,
    max_bytes: int = 0,
    signals: bool = False,
) -> list[tuple[str, str, dict | None, str | None, str | None]]:
    """Parse a Claude Code session JSONL into conversation turns.

    With *signals*, they include the empty "turn_signal" turns that only the
    sync needs, as those of Transcript do.

    If *max_bytes* > 0 and the file exceeds that size, only the last
    *max_bytes* are read (aligned to the next complete line boundary).
    This prevents OOM on very large session files.
    """
    try:
        file_size = os.path.getsize(jsonl_path) if max_bytes > 0 else 0
    except OSError:
        file_size = 0

    try:
        with open(jsonl_path, "r", errors="replace") as f:
            if max_bytes > 0 and file_size > max_bytes:
                f.seek(file_size - max_bytes)
                f.readline()  # discard partial line
                logger.warning(
                    "JSONL file %s is %d bytes, reading last %d bytes only",
                    jsonl_path, file_size, max_bytes,
                )
            lines = f.readlines()
    except OSError as e:
        logger.warning("parse_session_turns: failed to read %s: %s", jsonl_path, e)
        return []

    # Drop incomplete last line (mid-write by Claude Code)
    if lines and not lines[-1].endswith("\n"):
        lines.pop()

    turns = parse_session_turns_from_lines(lines, signals)
    if sum(map(len, lines)) > _TRIM_ABOVE:
        del lines
        _give_memory_back()
    return turns


# Need os for parse_session_turns
import os


class Transcript:
    """The turns of a transcript that grows: what parse_session_turns gives for
    the whole file, with its signals, but each look at it reads only what is new."""

    def __init__(self):
        self._file = GrowingFile()
        self._turns: list[tuple] = []  # of the lines that are done
        self._cards: dict[str, dict] = {}  # the questions in them, still without an answer or not

    def _start_over(self):
        self._turns.clear()
        self._cards.clear()

    def turns(self, jsonl_path: str) -> list[tuple[str, str, dict | None, str | None, str | None, str | None]]:
        try:
            lines = self._file.new_lines(jsonl_path, self._start_over)
            turns, lines_done, turns_done = _read_turns(
                (line.decode("utf-8", "replace") for line in lines), self._cards)
            self._file.done(lines_done)
        except OSError as e:
            logger.warning("Failed to read %s: %s", jsonl_path, e)
            return []
        self._turns += turns[:turns_done]
        # An answer that comes later is written into the card: not into this one.
        return [(role, content, copy.deepcopy(meta) if meta and "interactive" in meta else meta, *rest)
                for role, content, meta, *rest in _without_repeats(self._turns + turns[turns_done:])]


def parse_session_turns_from_lines(
    lines: list[str],
    signals: bool = False,
) -> list[tuple[str, str, dict | None, str | None, str | None, str | None]]:
    """Parse pre-read JSONL lines into fine-grained conversation turns.

    Returns a list of (role, content, metadata, jsonl_uuid, kind, timestamp) tuples:
    - role: "user", "assistant", or "system"
    - content: text content of the turn
    - metadata: dict with tool/interactive info, or None
    - jsonl_uuid: the JSONL entry's uuid for dedup
    - kind: "text", "tool_use", None (interactive/user/system), or what it
      says about the turn: "stop_hook", "interrupt", "rate_limit", "api_error",
      "slash_signal", "turn_signal"
    - timestamp: ISO 8601 timestamp from the JSONL entry, or None

    Each text segment and tool call becomes its own turn, so the
    conversation timeline has fine granularity matching the live view.
    """
    turns = _without_repeats(_read_turns(lines, {})[0])
    return turns if signals else [turn for turn in turns if turn[4] != "turn_signal"]


def _read_turns(lines, interactive_by_id: dict[str, dict]) -> tuple[list[tuple], int, int]:
    """The turns of these lines, how many of the lines are done, and how many
    turns they gave. Done means that no later line can change their turns, but
    for the answer to a question: *interactive_by_id*, tool_use_id → interactive
    entry, has to be the same one for the lines that follow.
    """
    turns: list[tuple[str, str, dict | None, str | None, str | None, str | None]] = []

    # Accumulate text blocks between tool calls
    text_parts: list[str] = []
    # Track interactive tool calls (AskUserQuestion / ExitPlanMode)
    pending_interactive: list[dict] = []
    # UUID for the current accumulated text segment
    text_uuid: str | None = None
    # Timestamp for the current accumulated text segment
    text_ts: str | None = None
    # When the first of pending_interactive was asked
    interactive_ts: str | None = None
    # An error of the API that may turn out to be the end of the turn
    api_error: tuple | None = None

    def flush_text():
        """Emit accumulated text as a kind='text' turn."""
        nonlocal text_uuid, text_ts
        if not text_parts:
            return
        text = "\n\n".join(t.strip() for t in text_parts if t.strip())
        # Strip legacy markers
        text = re.sub(r"\n?EXIT_SUCCESS\s*$", "", text).strip()
        text = re.sub(r"\n?EXIT_FAILURE:?.*$", "", text).strip()
        if text:
            turns.append(("assistant", text, None, text_uuid, "text", text_ts))
        text_parts.clear()
        text_uuid = None
        text_ts = None

    def flush_all():
        """Flush text + pending interactive items."""
        flush_text()
        if pending_interactive:
            meta = {"interactive": list(pending_interactive)}
            # Deterministic UUID from first tool_use_id for dedup on restart
            _first_tid = pending_interactive[0].get("tool_use_id", "")
            _interactive_uuid = f"interactive-{_first_tid}" if _first_tid else None
            turns.append(("assistant", "", meta, _interactive_uuid, None, interactive_ts))
            pending_interactive.clear()

    def end_with_error():
        nonlocal api_error
        if api_error:
            flush_all()
            turns.append(api_error)
            api_error = None

    def read_entry(line: str):
        """Add what one line of the transcript says to the turns."""
        nonlocal text_uuid, text_ts, interactive_ts, api_error
        line = line.strip()
        if not line:
            return
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            logger.debug("Skipped malformed JSONL line in parse_jsonl_to_turns")
            return
        if "\\ud" in line:
            # Half an emoji, cut off by a length limit: SQLite refuses it.
            entry = json.loads(json.dumps(entry, ensure_ascii=False).encode("utf-8", "replace"))

        entry_type = entry.get("type")
        entry_uuid = entry.get("uuid")  # present on user/assistant entries
        entry_ts = entry.get("timestamp")  # ISO 8601, e.g. "2026-03-24T17:02:44.544Z"

        if entry_type in ("user", "assistant"):
            api_error = None  # Claude Code has gone on after it

        if entry_type == "user":
            msg = entry.get("message", {})
            content = msg.get("content", "")
            if is_hidden_meta_entry(entry):
                return
            # Check for tool_result in list-type content
            if isinstance(content, list):
                has_tool_result = False
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_result":
                        has_tool_result = True
                        tool_use_id = block.get("tool_use_id", "")
                        if tool_use_id in interactive_by_id:
                            result_content = block.get("content", "")
                            # Ensure answer is always a string (content
                            # can be a list of content blocks in the API)
                            if isinstance(result_content, list):
                                result_content = " ".join(
                                    b.get("text", "") if isinstance(b, dict) else str(b)
                                    for b in result_content
                                ).strip() or ""
                            # Faithful classification by *outcome*, not by
                            # tool name. The parser otherwise turns every
                            # AskUserQuestion/ExitPlanMode tool_use into an
                            # interactive card unconditionally — but a call
                            # rejected by CC's input-schema validation
                            # (InputValidationError — e.g. an AskUserQuestion
                            # whose question has <2 options) never reached the
                            # user: no card was shown, no PreToolUse hook fired.
                            # It is not an interactive card — it is just a
                            # failed tool call. Reclassify it as a normal
                            # tool_use turn (the same path every other tool
                            # takes) so it stays faithfully and completely in
                            # the timeline, but never as a clickable question.
                            # Not dropped (that would lose it); not a card (it
                            # never was one).
                            if (block.get("is_error")
                                    and "InputValidationError" in str(result_content)):
                                _rejected = interactive_by_id.pop(tool_use_id, None)
                                if (_rejected is not None
                                        and _rejected in pending_interactive):
                                    pending_interactive.remove(_rejected)
                                    flush_text()
                                    _rname = ("AskUserQuestion"
                                              if _rejected.get("type") == "ask_user_question"
                                              else "ExitPlanMode")
                                    turns.append((
                                        "assistant",
                                        f"> `{_rname}` — rejected: InputValidationError",
                                        {"tool_name": _rname,
                                         "tool_use_id": tool_use_id,
                                         "is_error": True},
                                        f"tool-{tool_use_id}",
                                        "tool_use",
                                        entry_ts,
                                    ))
                                continue
                            interactive_by_id[tool_use_id]["answer"] = result_content
                            derive_selected_index(interactive_by_id[tool_use_id])
                            # Flush so each interactive Q&A becomes its
                            # own message bubble.
                            flush_all()
                if has_tool_result:
                    return
                # Extract text from list content blocks (e.g. interrupt messages)
                content = "\n".join(
                    b.get("text", "") for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                ).strip()
                if not content:
                    return
            # Real user message = string content (not tool_result list)
            if isinstance(content, str) and content.strip():
                stripped = content.strip()
                # Claude Code paste wrapper (<pasted_content id=…>) — unwrap
                # before any prefix check below so a pasted web/task prompt
                # is classified and content-matched on its real text.
                stripped = unwrap_pasted_content(stripped)
                # Compact summary → system message instead of user.  CC flags
                # it with isCompactSummary (checked before the tag filters
                # below so a flagged summary is never dropped); the text
                # prefix is the fallback for entries without the flag.  CC
                # may put a preamble line in front of the summary (e.g.
                # "<artifact-content-authored-by-others/>\nThe summarized
                # conversation included Artifact content…") — drop it so the
                # system bubble opens on the summary itself.
                _cs_idx = stripped.find(_COMPACT_SUMMARY_PREFIX)
                if entry.get("isCompactSummary") or _cs_idx == 0:
                    flush_all()
                    _compact_uuid = f"sys-{hashlib.md5(content.encode()).hexdigest()[:16]}"
                    _compact_text = (stripped[_cs_idx:]
                                     if _cs_idx > 0 and stripped[_cs_idx - 1] == "\n"
                                     else content)
                    # entry_uuid lets sync convert a summary that an older
                    # parser imported as a USER row (jsonl_uuid=entry uuid).
                    _compact_meta = {"entry_uuid": entry_uuid} if entry_uuid else None
                    turns.append(("system", _compact_text, _compact_meta, _compact_uuid, None, entry_ts))
                    return
                # Slash-command wrapper.  The <command-name>/<command-message>
                # prefixes are owned exclusively by _parse_command_wrapper —
                # they must NOT fall through to the system-injection skip-list
                # below, because that would silently drop any wrapper shape
                # we fail to recognize (e.g. when CC ships a new tag order
                # or renames a tag).  Parse failure inside the wrapper
                # namespace is logged so drift is observable instead of
                # vanishing into the skip path.
                if (stripped.startswith("<command-name>")
                        or stripped.startswith("<command-message>")):
                    _parsed = _parse_command_wrapper(stripped)
                    if _parsed:
                        _cmd, _args = _parsed
                        flush_all()
                        turns.append(("user", f"{_cmd} {_args}".rstrip(), None, entry_uuid, "slash_signal", entry_ts))
                    else:
                        logger.warning(
                            "jsonl_parser: unrecognized <command-*> wrapper shape, "
                            "dropping turn (uuid=%s shape=%r)",
                            entry_uuid, stripped[:200],
                        )
                    return
                # System-injected messages — not real user input, drop silently
                # (by design; these are CC's local-command output / system
                # reminders, none of which belong in the conversation
                # transcript).
                if stripped.startswith(("<local-command-caveat>", "<local-command-stdout>", "<system-reminder>")):
                    return
                # What a background task has to say isn't shown either, but
                # Claude answers it: a turn has begun. (No flush: text on both
                # sides of it is one message.)
                if stripped.startswith("<task-notification>"):
                    turns.append(("user", "", None, entry_uuid, "turn_signal", entry_ts))
                    return
                # Interrupt marker → system message with kind="interrupt"
                if is_interrupt_message(stripped):
                    flush_all()
                    # Strip brackets for display: "[Request interrupted by user]" → "Request interrupted by user"
                    display = stripped[1:-1]
                    turns.append(("system", display, None, entry_uuid, "interrupt", entry_ts))
                    return
                flush_all()
                clean = strip_agent_preamble(stripped)
                turns.append(("user", clean, None, entry_uuid, None, entry_ts))

        elif entry_type == "assistant":
            msg = entry.get("message", {})
            # Skip subagent messages
            if entry.get("parent_tool_use_id"):
                return
            # The API refused: this is the end of the turn, and no Stop hook
            # comes. After "invalid_request" Claude Code mostly tries again
            # (with a shorter text): there the end is a turn_duration.
            if entry.get("isApiErrorMessage"):
                texts = [
                    b.get("text", "") for b in msg.get("content", [])
                    if isinstance(b, dict) and b.get("type") == "text"
                ]
                kind = "rate_limit" if entry.get("error") == "rate_limit" else "api_error"
                shown = " ".join(t.strip() for t in texts if t.strip()) or kind.replace("_", " ").capitalize()
                api_error = ("system", shown, None, entry_uuid, kind, entry_ts)
                if entry.get("error") != "invalid_request":
                    end_with_error()
                return
            # Skip CC's internal bootstrap synthetic ack
            # ("No response requested." paired with isMeta user
            # "Continue from where you left off."). model="<synthetic>"
            # is CC's sentinel — the meta user is already dropped by
            # is_hidden_meta_entry above, this drops the matching ack.
            if msg.get("model") == "<synthetic>":
                return
            for block in msg.get("content", []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text", "").strip():
                    if not _is_image_metadata(block["text"]):
                        text_parts.append(block["text"])
                        if text_uuid is None and entry_uuid:
                            text_uuid = entry_uuid
                        if text_ts is None and entry_ts:
                            text_ts = entry_ts
                elif (block.get("type") == "thinking"
                        and entry.get("thinkingDisplay") == "updates"
                        and (block.get("thinking") or "").strip()):
                    # Progress update. With thinking display "updates"
                    # (request `thinking: {display: "updates"}`), the
                    # reasoning stays an empty signed thinking block and
                    # the model's short user-facing progress note arrives
                    # as a separate NON-empty thinking block. Those notes
                    # used to be text blocks, so they become text turns.
                    # Gated on thinkingDisplay: older sessions without it
                    # carry raw reasoning in non-empty thinking blocks.
                    # Own turn + "update-" uuid so it never merges into a
                    # neighbouring text turn or collides with its uuid.
                    flush_text()
                    turns.append((
                        "assistant",
                        block["thinking"].strip(),
                        {"thinking_update": True},
                        f"update-{entry_uuid}" if entry_uuid else None,
                        "text",
                        entry_ts,
                    ))
                elif block.get("type") == "tool_use":
                    tool_name = block.get("name", "")
                    tool_input = block.get("input")
                    if not isinstance(tool_input, dict):
                        tool_input = {}
                    tool_use_id = block.get("id", "")

                    if tool_name in ("AskUserQuestion", "ExitPlanMode"):
                        # Interactive: flush text, set up interactive state
                        flush_text()
                        if tool_name == "AskUserQuestion":
                            entry_data = {
                                "type": "ask_user_question",
                                "tool_use_id": tool_use_id,
                                "questions": _well_formed_questions(tool_input.get("questions")),
                                "answer": None,
                            }
                        else:
                            entry_data = {
                                "type": "exit_plan_mode",
                                "tool_use_id": tool_use_id,
                                "allowedPrompts": tool_input.get("allowedPrompts", []),
                                "plan": str(tool_input.get("plan") or ""),
                                "answer": None,
                            }
                        if not pending_interactive:
                            interactive_ts = entry_ts
                        pending_interactive.append(entry_data)
                        interactive_by_id[tool_use_id] = entry_data
                    else:
                        # Regular tool: flush text, emit tool_use turn
                        flush_text()
                        summary = format_tool_summary(tool_name, tool_input)
                        if summary:
                            tool_uuid = f"tool-{tool_use_id}" if tool_use_id else None
                            tool_meta = {"tool_name": tool_name, "tool_use_id": tool_use_id}
                            if tool_name == "Skill":
                                tool_meta.update(skill_turn_metadata(tool_input))
                            else:
                                # Full paths for the project Assets index — the
                                # summary truncates non-media paths and drops
                                # NotebookEdit / SendUserFile paths entirely.
                                if tool_name in ("Read", "Edit", "Write", "MultiEdit"):
                                    _fp = tool_input.get("file_path")
                                elif tool_name == "NotebookEdit":
                                    _fp = tool_input.get("notebook_path")
                                else:
                                    _fp = None
                                if isinstance(_fp, str) and _fp:
                                    tool_meta["file_path"] = _fp
                                if tool_name == "SendUserFile":
                                    _files = tool_input.get("files")
                                    if isinstance(_files, list):
                                        _files = [f for f in _files if isinstance(f, str) and f]
                                        if _files:
                                            tool_meta["files"] = _files
                            turns.append(("assistant", summary, tool_meta, tool_uuid, "tool_use", entry_ts))

        elif entry_type == "system":
            subtype = entry.get("subtype", "")
            if subtype == "turn_duration":
                end_with_error()
                return
            flush_all()
            content = entry.get("content", "")
            if subtype or content:
                label = content or subtype.replace("_", " ")
                _kind = "stop_hook" if subtype == "stop_hook_summary" else None
                # Use entry uuid when available (stop_hook_summary has one);
                # fall back to content-derived hash for other system entries.
                _sys_uuid = entry_uuid or f"sys-{hashlib.md5(label.encode()).hexdigest()[:16]}"
                turns.append(("system", label, None, _sys_uuid, _kind, entry_ts))

        elif entry_type == "attachment":
            # Text that the user sent while the agent was working. Claude Code
            # gives it to the model between two calls and writes no user entry.
            # Its timestamp is the time of sending, before the entries above it.
            queued = entry.get("attachment") or {}
            if (queued.get("type") == "queued_command" and queued.get("commandMode") == "prompt"
                    and (queued.get("origin") or {}).get("kind") == "human"):
                prompt = queued["prompt"]
                if isinstance(prompt, list):
                    prompt = "\n".join(b["text"] for b in prompt if b.get("type") == "text")
                if prompt.strip():
                    flush_all()
                    turns.append(("user", strip_agent_preamble(prompt.strip()), {"queued_prompt": True},
                                  entry_uuid, None, entry_ts))

    lines_done = turns_done = 0
    for number, line in enumerate(lines, 1):
        try:
            read_entry(line)
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            # An unknown shape must not cost the user the rest of the chat.
            logger.warning("jsonl_parser: skipped an entry of unknown shape (%s): %.200s", e, line)
        if not text_parts and not pending_interactive and not api_error:
            lines_done, turns_done = number, len(turns)

    # Flush remaining
    flush_all()
    return turns, lines_done, turns_done


def _without_repeats(turns: list[tuple]) -> list[tuple]:
    """Drop user turns with a UUID that was there before. By UUID only: the same
    message can legitimately appear before and after compact."""
    seen_uuids: set[str] = set()
    kept = []
    for turn in turns:
        role, uuid = turn[0], turn[3]
        if role == "user" and uuid:
            if uuid in seen_uuids:
                continue
            seen_uuids.add(uuid)
        kept.append(turn)
    return kept


# ---------------------------------------------------------------------------
# Backward-compat aliases (underscore-prefixed names used by existing code)
# ---------------------------------------------------------------------------

_parse_session_turns = parse_session_turns
_parse_session_turns_from_lines = parse_session_turns_from_lines
_is_wrapped_prompt = is_wrapped_prompt
_merge_interactive_meta = merge_interactive_meta
_strip_agent_preamble = strip_agent_preamble
_unwrap_pasted_content = unwrap_pasted_content
_format_tool_summary = format_tool_summary
_parse_xylocopa_marker = parse_xylocopa_marker
_parse_agenthive_marker = parse_agenthive_marker  # legacy alias
_derive_selected_index = derive_selected_index
_XYLOCOPA_PROMPT_MARKER = XYLOCOPA_PROMPT_MARKER
_AGENTHIVE_PROMPT_MARKER = AGENTHIVE_PROMPT_MARKER  # legacy alias
_PREAMBLE_PREFIX = PREAMBLE_PREFIX
