"""In-memory per-tool permission manager for non-skip-permissions agents.

When an agent runs without --dangerously-skip-permissions, the PreToolUse
HTTP hook blocks until the user approves or denies each tool call from the
web UI.  This module manages the pending requests, "always allow" session
rules, and the asyncio event gates that unblock the hook handler.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field

from outside_changes import Record

logger = logging.getLogger("orchestrator.permissions")

# Tools that are always safe — auto-allow even for supervised agents.
# These are read-only and can't modify the filesystem.
SAFE_TOOLS = frozenset({
    "Read", "Glob", "Grep", "WebSearch", "WebFetch",
    "TodoRead", "Task", "TaskOutput",
})


@dataclass
class PermissionRequest:
    id: str
    agent_id: str
    tool_name: str
    tool_input: dict
    summary: str
    tool_use_id: str = ""   # id of the triggering tool_use block — exact card routing
    created_at: float = field(default_factory=time.time)
    event: asyncio.Event = field(default_factory=asyncio.Event)
    decision: str | None = None   # "allow" / "deny"
    reason: str | None = None
    updated_input: dict | None = None   # updatedInput payload for AskUserQuestion answers
    outside: bool = False       # asked by the safety hook (outside_changes.py)


@dataclass
class Question:
    """What the user is asked about a call, for all hooks that wait for the answer."""
    answer: asyncio.Task    # ("allow" or "deny", reason)
    nobody: asyncio.Event   # none of them waits any more
    hooks: int = 0


class PermissionManager:
    """Manages pending tool-permission requests and per-agent session rules."""

    def __init__(self):
        self._pending: dict[str, PermissionRequest] = {}     # request_id → request
        self._always_allow: dict[str, set[str]] = {}         # agent_id → {"Bash", "Edit", ...}
        self._allowed_calls: dict[str, dict[str, str]] = {}  # agent_id → {tool_use_id: tool}, not ended yet
        self.questions: dict[tuple, Question] = {}           # (agent_id, tool_use_id) → what two hooks wait for
        self.outside = Record()                              # what agents do outside their own work

    # ------------------------------------------------------------------
    # Always-allow rules
    # ------------------------------------------------------------------
    def add_always_allow(self, agent_id: str, tool_name: str):
        """Add a tool to the always-allow set for this agent's session."""
        self._always_allow.setdefault(agent_id, set()).add(tool_name)
        logger.info("permissions: always-allow %s for agent %s", tool_name, agent_id[:8])

    def check_always_allow(self, agent_id: str, tool_name: str) -> bool:
        """Check if this tool is always-allowed for the agent."""
        rules = self._always_allow.get(agent_id)
        if not rules:
            return False
        return tool_name in rules

    # ------------------------------------------------------------------
    # Allowed calls: Claude Code may ask about them once more (PermissionRequest)
    # ------------------------------------------------------------------
    def begin_call(self, agent_id: str, tool_use_id: str, tool_name: str):
        self._allowed_calls.setdefault(agent_id, {})[tool_use_id] = tool_name

    def end_call(self, agent_id: str, tool_use_id: str):
        self._allowed_calls.get(agent_id, {}).pop(tool_use_id, None)
        self.questions.pop((agent_id, tool_use_id), None)

    def call_allowed(self, agent_id: str, tool_name: str) -> bool:
        """A PermissionRequest names only the tool, not the call."""
        return tool_name in self._allowed_calls.get(agent_id, {}).values()

    def clear_agent(self, agent_id: str):
        """Remove all rules and deny pending requests for a stopped agent."""
        self._always_allow.pop(agent_id, None)
        self._allowed_calls.pop(agent_id, None)
        self.questions = {call: question for call, question in self.questions.items() if call[0] != agent_id}
        self.outside.clear_agent(agent_id)
        # Deny any pending requests (agent is stopping)
        to_remove = [rid for rid, req in self._pending.items() if req.agent_id == agent_id]
        for rid in to_remove:
            req = self._pending.pop(rid)
            req.decision = "deny"
            req.reason = "Agent stopped"
            req.event.set()
        if to_remove:
            logger.info("permissions: cleared %d pending for agent %s", len(to_remove), agent_id[:8])

    # ------------------------------------------------------------------
    # Request lifecycle
    # ------------------------------------------------------------------
    def create_request(
        self, agent_id: str, tool_name: str, tool_input: dict, summary: str,
        tool_use_id: str = "", request_id: str = "",
    ) -> PermissionRequest:
        """Create a pending permission request. Returns immediately."""
        import secrets
        request_id = request_id or secrets.token_hex(8)
        req = PermissionRequest(
            id=request_id,
            agent_id=agent_id,
            tool_name=tool_name,
            tool_input=tool_input,
            summary=summary,
            tool_use_id=tool_use_id,
        )
        self._pending[request_id] = req
        logger.info(
            "permissions: created request %s for agent %s tool=%s",
            request_id, agent_id[:8], tool_name,
        )
        return req

    async def wait_for_decision(self, request_id: str) -> tuple[str, str | None, dict | None]:
        """Block until the user responds. Returns (decision, reason, updated_input)."""
        req = self._pending.get(request_id)
        if not req:
            return ("deny", "Request not found", None)
        await req.event.wait()
        # Clean up
        self._pending.pop(request_id, None)
        return (req.decision or "deny", req.reason, req.updated_input)

    def respond(self, request_id: str, decision: str, reason: str | None = None, updated_input: dict | None = None) -> bool:
        """Resolve a pending request. Returns False if not found."""
        req = self._pending.get(request_id)
        if not req:
            return False
        req.decision = decision
        req.reason = reason
        req.updated_input = updated_input
        req.event.set()
        logger.info(
            "permissions: resolved %s → %s (agent %s, tool=%s)",
            request_id, decision, req.agent_id[:8], req.tool_name,
        )
        return True

    def get(self, request_id: str) -> PermissionRequest | None:
        return self._pending.get(request_id)

    def discard(self, req: PermissionRequest):
        """Forget a request nobody waits for any more: a late answer has no effect."""
        if self._pending.get(req.id) is req:
            del self._pending[req.id]

    def get_pending(self, agent_id: str | None = None) -> list[dict]:
        """Return pending requests, optionally filtered by agent."""
        results = []
        for req in self._pending.values():
            if agent_id and req.agent_id != agent_id:
                continue
            results.append({
                "request_id": req.id,
                "agent_id": req.agent_id,
                "tool_name": req.tool_name,
                "tool_input": req.tool_input,
                "summary": req.summary,
                "created_at": req.created_at,
            })
        return results

    def find_pending_by_tool(self, agent_id: str, tool_name: str) -> str | None:
        """Find a pending request by agent_id and tool_name. Returns request_id or None."""
        for req in self._pending.values():
            if req.agent_id == agent_id and req.tool_name == tool_name:
                return req.id
        return None

    def find_pending_by_tool_use_id(self, agent_id: str, tool_use_id: str) -> str | None:
        """Find a pending request by agent_id and the triggering tool_use_id.

        Exact match — unlike find_pending_by_tool (tool-name only), this
        cannot return a sibling card's request when several interactive
        cards are pending for the same agent at the same time.
        """
        if not tool_use_id:
            return None
        for req in self._pending.values():
            if req.agent_id == agent_id and req.tool_use_id == tool_use_id:
                return req.id
        return None
