"""A transcript that grows is read on from where the last look stopped. The
result has to be that of reading the whole file, wherever the looks fall."""

import json
import os

import pytest

from jsonl_parser import Transcript, parse_session_turns
from session_history import UsageCount, sum_jsonl_usage


def user(uuid, content, **more):
    return {"type": "user", "uuid": uuid, "timestamp": f"T-{uuid}", "message": {"content": content}, **more}


def says(uuid, *blocks, **message):
    return {"type": "assistant", "uuid": uuid, "timestamp": f"T-{uuid}", "message": {"content": list(blocks), **message}}


def text(words):
    return {"type": "text", "text": words}


def call(call_id, name, **given):
    return {"type": "tool_use", "id": call_id, "name": name, "input": given}


def result(uuid, call_id, content="ok", **more):
    return user(uuid, [{"type": "tool_result", "tool_use_id": call_id, "content": content, **more}])


ASK = {"questions": [{"question": "Which?", "options": [{"label": "Red"}, {"label": "Blue"}]}]}
USAGE = {"input_tokens": 3, "output_tokens": 5, "cache_creation_input_tokens": 7}
ENTRIES = [
    user("u1", "Paint it 🎨"),
    says("a1", text("First "), id="m1", usage=USAGE), says("a2", text("second."), id="m1", usage=USAGE),
    says("a3", call("t1", "Read", file_path="/x/a.py"), id="m2", usage=USAGE), result("r1", "t1"),
    # A question and its answer, with text on both sides
    says("a4", text("I have to ask."), call("q1", "AskUserQuestion", **ASK)), result("r2", "q1", 'answered: "Which?"="Blue"'),
    says("a5", text("Blue it is.")),
    # A question that gets its answer only after the user wrote something else
    says("a6", call("q2", "AskUserQuestion", **ASK)), user("u2", "wait"), says("a7", text("Waiting.")),
    result("r3", "q2", 'answered: "Which?"="Red"'), says("a8", text("Red then.")),
    # One that never was a question, and a plan
    says("a9", call("q3", "AskUserQuestion", questions=[])), result("r4", "q3", "InputValidationError: too few", is_error=True),
    says("b1", call("p1", "ExitPlanMode", plan="# Plan")), result("r5", "p1", "Yes, manual approval"),
    {"type": "system", "uuid": "s1", "subtype": "stop_hook_summary"},
    user("u1", "Paint it 🎨"),  # a resumed session repeats its entries
    user("u3", "This session is being continued from a previous conversation", isCompactSummary=True),
    "no JSON", {"type": "assistant", "message": None}, says("b2", text("The end."), id="m3", usage=USAGE),
]
WHOLE = b"".join((e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)).encode() + b"\n" for e in ENTRIES)


@pytest.fixture()
def path(tmp_path):
    return str(tmp_path / "s1.jsonl")


def grow(path, start, end):
    with open(path, "ab") as f:
        f.write(WHOLE[start:end])


def test_the_example_has_all_kinds_of_turns(path):
    grow(path, 0, len(WHOLE))
    turns = parse_session_turns(path)
    assert {t[0] for t in turns} == {"user", "assistant", "system"}
    answers = [t[2]["interactive"][0]["selected_index"] for t in turns if t[2] and "interactive" in t[2]]
    assert answers == [1, 0, 1]
    assert [t[1] for t in turns].count("Paint it 🎨") == 1


@pytest.mark.parametrize("step", [1, 7, 61, 400])
def test_it_gives_what_the_whole_file_gives(path, tmp_path, step):
    transcript, usage = Transcript(), UsageCount()
    for start in range(0, len(WHOLE), step):
        grow(path, start, start + step)
        if step == 1 and WHOLE[start:start + 1] != b"\n" and start % 50:
            continue  # nothing new is complete
        assert transcript.turns(path) == parse_session_turns(path)
        complete = tmp_path / "complete"
        complete.write_bytes(WHOLE[:WHOLE.rfind(b"\n", 0, start + step) + 1])
        assert usage.totals(path) == sum_jsonl_usage(str(complete))
    assert usage.totals(path)["output_tokens"] == 15  # m1 counts once


def test_only_what_is_new_is_read(path, monkeypatch):
    import jsonl_parser
    read = []
    real = jsonl_parser._read_turns
    monkeypatch.setattr(jsonl_parser, "_read_turns", lambda lines, cards: real(read.append(list(lines)) or read[-1], cards))
    transcript = Transcript()
    grow(path, 0, len(WHOLE))
    transcript.turns(path)
    with open(path, "a") as f:
        f.write(json.dumps(user("u9", "one more")) + "\n")
    assert transcript.turns(path)[-1][1] == "one more"
    # The last line was text, and more text would belong to the same turn.
    assert [len(lines) for lines in read] == [len(ENTRIES), 2]


def _replaced(path):
    with open(path + ".new", "wb") as f:
        f.write(WHOLE[WHOLE.index(b"\n") + 1:])
    os.replace(path + ".new", path)


def _shorter(path):
    with open(path, "r+b") as f:
        f.truncate(WHOLE.index(b"\n") + 1)


def _rewritten(path):
    with open(path, "r+b") as f:
        f.write(WHOLE[WHOLE.index(b"\n") + 1:] + WHOLE)


@pytest.mark.parametrize("change", [_replaced, _shorter, _rewritten])
def test_another_file_is_read_from_its_start(path, change):
    transcript, usage = Transcript(), UsageCount()
    grow(path, 0, len(WHOLE))
    transcript.turns(path), usage.totals(path)
    change(path)
    assert transcript.turns(path) == parse_session_turns(path)
    assert usage.totals(path) == sum_jsonl_usage(path)


def test_an_answer_doesnt_change_turns_given_out_before(path):
    lines = [json.dumps(e).encode() + b"\n" for e in (says("a6", call("q2", "AskUserQuestion", **ASK)), user("u2", "wait"))]
    with open(path, "wb") as f:
        f.writelines(lines)
    transcript = Transcript()
    before = transcript.turns(path)
    with open(path, "ab") as f:
        f.write(json.dumps(result("r3", "q2", '"Which?"="Red"')).encode() + b"\n")
    assert transcript.turns(path)[0][2]["interactive"][0]["answer"]
    assert before[0][2]["interactive"][0]["answer"] is None


def test_a_missing_file_has_nothing(path):
    transcript, usage = Transcript(), UsageCount()
    grow(path, 0, len(WHOLE))
    whole = transcript.turns(path), usage.totals(path)
    os.rename(path, path + ".away")
    assert (transcript.turns(path), usage.totals(path)["turn_count"]) == ([], 0)
    os.rename(path + ".away", path)
    assert (transcript.turns(path), usage.totals(path)) == whole
