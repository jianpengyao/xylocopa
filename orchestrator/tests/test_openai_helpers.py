"""The small OpenAI calls: titles, hints, names, voice clean-up. OpenAI itself is never asked."""

import json
import re
import types

import pytest

from models import Task, TaskStatus


class FakeOpenAI:
    """Answers every chat completion with *text*, and keeps what it was asked."""

    def __init__(self, text, finish_reason="stop", before_answer=None):
        self.asked = []

        async def create(**kw):
            self.asked.append(kw)
            if before_answer:
                before_answer()
            message = types.SimpleNamespace(content=text)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message, finish_reason=finish_reason)])

        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=create))


async def _refine(client, monkeypatch, text, answer, **kw):
    fake = FakeOpenAI(answer, **kw)
    monkeypatch.setattr("voice.OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("voice._get_client", lambda: fake)
    resp = await client.post("/api/voice/refine", json={"text": text})
    assert resp.status_code == 200
    return resp.json()["text"], fake.asked[0]


# ---- Voice ----

DICTATION = "嗯 第一 修复登录页面 第二 跑一下测试 第三 如果测试没过先别提交 " * 60  # about five minutes


@pytest.mark.anyio
async def test_a_clean_up_that_was_cut_does_not_replace_the_dictation(client, monkeypatch):
    """The page deletes the recording and the raw text as soon as it has the answer."""
    text, asked = await _refine(client, monkeypatch, DICTATION, DICTATION[:1100], finish_reason="length")
    assert text == DICTATION.strip()
    assert asked["max_completion_tokens"] > 2 * len(DICTATION.strip())


@pytest.mark.anyio
@pytest.mark.parametrize("answer", [
    "",
    "用户想修复登录页面并跑测试。",  # a summary
    "Sure! " + "Here is how the middleware works. " * 200,  # an answer
])
async def test_an_answer_or_a_summary_does_not_replace_the_dictation(client, monkeypatch, answer):
    text, _ = await _refine(client, monkeypatch, DICTATION, answer)
    assert text == DICTATION.strip()


@pytest.mark.anyio
@pytest.mark.parametrize("raw, answer", [
    ("嗯 就是说 那个 中间件 为什么 为什么 每次都跑两遍", "中间件为什么每次都跑两遍？"),
    ("um", "Um."),
    ("um uh yes", "Yes."),
])
async def test_a_clean_up_is_used_also_when_filler_words_are_gone(client, monkeypatch, raw, answer):
    text, asked = await _refine(client, monkeypatch, raw, f"<transcript>\n{answer}\n</transcript>")
    assert text == answer
    assert raw in asked["messages"][1]["content"]


# ---- Task titles ----

async def _title_after(db_session, monkeypatch, before_answer=None):
    import openai
    from routers import tasks

    text = "Please look at why the login page sends people back to the start page on Safari"
    task = Task(title="Please look at why the login page sends people back to...", description=text,
                status=TaskStatus.INBOX)
    db_session.add(task)
    db_session.commit()

    def meanwhile():
        if before_answer:
            before_answer(task)
            db_session.commit()

    monkeypatch.setattr(tasks, "OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("database.SessionLocal", lambda: db_session)
    monkeypatch.setattr(db_session, "close", lambda: None)
    monkeypatch.setattr(openai, "AsyncOpenAI",
                        lambda **kw: FakeOpenAI('{"title": "Fix Safari login redirect"}', before_answer=meanwhile))
    await tasks._generate_title_background(task.id, text, task.title)
    db_session.refresh(task)
    return task.title


@pytest.mark.anyio
async def test_the_generated_title_replaces_the_shortened_text(db_session, monkeypatch):
    assert await _title_after(db_session, monkeypatch) == "Fix Safari login redirect"


@pytest.mark.anyio
async def test_a_title_the_user_typed_meanwhile_stays(db_session, monkeypatch):
    def rename(task):
        task.title = "Safari login"

    assert await _title_after(db_session, monkeypatch, before_answer=rename) == "Safari login"


# ---- Bookmarks and project hints ----

@pytest.mark.anyio
@pytest.mark.parametrize("emoji, written, shown", [
    ("🐛", "🐛 stale page fixed", "stale page fixed"),
    ("🛠️", "🛠 stale page fixed", "stale page fixed"),
    ("🛠", "🛠️ stale page fixed", "stale page fixed"),
    ("🐛", "stale page fixed", "stale page fixed"),
    ("", "stale page fixed", "stale page fixed"),
])
async def test_the_emoji_of_a_title_is_there_once(monkeypatch, emoji, written, shown):
    from routers import bookmarks, projects

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    for ask, key, snapshot in ((bookmarks._call_llm_for_bookmark, "summary", {"target": "x"}),
                               (projects._call_llm_for_hint, "hint", {"turns": ["x"]})):
        fake = FakeOpenAI(json.dumps({"emoji": emoji, key: written}))
        monkeypatch.setattr("openai.AsyncOpenAI", lambda **kw: fake)
        assert await ask(snapshot) == (emoji, shown)


# ---- Model names ----

def test_only_config_names_an_openai_model():
    """OpenAI ends its models after a few years: one place to change them."""
    from pathlib import Path

    root = Path(__file__).parents[1]
    named = [str(f.relative_to(root)) for f in root.rglob("*.py") if f.parts[-2] != "tests"
             and re.search(r'"(gpt-[\w.-]+|whisper-1)"', f.read_text())]
    assert named == ["config.py"]


def test_the_successors_get_the_parameters_they_accept():
    from openai_quick import quick_params

    for old in ("gpt-4o-mini", "gpt-3.5-turbo", "llama-3.3-70b"):  # the last one through OPENAI_BASE_URL
        assert quick_params(60, 0.3, old) == {"model": old, "max_tokens": 60, "temperature": 0.3}
    for thinks in ("gpt-5-mini", "o4-mini", "gpt-6.2-sol"):  # refuse "none"
        assert quick_params(60, 0.3, thinks)["reasoning_effort"] == "low"
    new = quick_params(60, 0.3, "gpt-6-luna")
    assert new["reasoning_effort"] == "none" and new["max_completion_tokens"] > 60
    assert "temperature" not in new and "max_tokens" not in new
