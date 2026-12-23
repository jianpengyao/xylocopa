"""What the prompts of the attention assistant say about the app is true."""

import json
import time
from datetime import datetime

import pytest

from attention import actions, compiler, conditions
from models import Agent, AgentStatus, AttentionJob


def _examples():
    """The conditions that the scheduling rules show the model."""
    text, found = compiler.SCHEDULING_RULES, []
    start = text.find('{"condition"')
    while start >= 0:
        example, _ = json.JSONDecoder().raw_decode(text[start:])
        found.append(example["condition"])
        start = text.find('{"condition"', start + 1)
    return found


def _with_id(node, agent_id):
    return json.loads(json.dumps(node).replace("<id>", agent_id))


@pytest.fixture()
def agent(db_session, sample_project):
    agent = Agent(project=sample_project.name, name="Checkout", status=AgentStatus.EXECUTING)
    db_session.add(agent)
    db_session.commit()
    return agent


def test_every_example_is_a_condition_that_the_app_accepts(agent):
    done, limit = _examples()
    for example in (done, limit):
        conditions.validate(_with_id(example, agent.id))
    assert done["signal"] == "agent.is_generating"
    assert "all" in limit


def test_the_example_of_a_limit_is_silent_while_nothing_moves(db_session, agent):
    """A bare "gte" notified every five minutes for as long as the agent stood at 85%."""
    condition, memo, fired = _with_id(_examples()[1], agent.id), {}, []
    for percent in (70, 79, 85, 85, 85, 90, 90, 20, 20, 81):
        agent.context_percent = percent
        db_session.commit()
        fired.append(conditions.evaluate(condition, db_session, memo))
    assert fired == [False, False, True, False, False, True, False, False, False, True]


def test_pending_jobs_are_listed_with_their_days_and_in_local_time(db_session, monkeypatch):
    """The assistant answered with UTC times, and took a job for weekdays for a daily one."""
    db_session.add(AttentionJob(kind="reminder", title="Stand-up", trigger_type="every", action_type="notify",
                                trigger_config=json.dumps({"daily_at": "09:30", "weekdays": [0, 1, 2, 3, 4]}),
                                action_config="{}", status="active", next_run_at=datetime(2026, 12, 28, 17, 30)))
    db_session.commit()
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        text = compiler.build_jobs_context(db_session)
    finally:
        monkeypatch.undo()
        time.tzset()
    assert '"weekdays": [0, 1, 2, 3, 4]' in text
    assert "2026-12-28 09:30 Monday" in text and "17:30" not in text


@pytest.mark.asyncio
async def test_a_digest_is_told_how_much_the_notification_shows(db_session, agent, monkeypatch):
    asked, shown = [], []
    monkeypatch.setattr(actions, "_claude_p", lambda prompt: (asked.append(prompt), (0, "x" * 2000, ""))[1])
    monkeypatch.setattr("notify.notify", lambda channel, agent_id, title, body, **kw: shown.append(body))
    job = AttentionJob(kind="digest", title="Digest", trigger_type="every", trigger_config="{}", action_type="run_prompt",
                       action_config=json.dumps({"prompt": "What did my agents do?", "include_agent_state": True}))
    await actions._run_run_prompt(job, db_session)
    assert asked[0].startswith("What did my agents do?")
    assert f"first {len(shown[0])} characters" in asked[0]
    assert "Checkout" in asked[0]
