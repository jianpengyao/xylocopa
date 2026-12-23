"""The small OpenAI calls: titles, hints, names, voice clean-up. OpenAI itself is never asked."""


# ---- Model names ----

def test_only_config_names_an_openai_model():
    """gpt-4o-mini and whisper-1 end in 2027: one place to change them."""
    from pathlib import Path

    root = Path(__file__).parents[1]
    named = [str(f.relative_to(root)) for f in root.rglob("*.py") if f.parts[-2] != "tests"
             and ('"gpt-4o-mini"' in f.read_text() or '"whisper-1"' in f.read_text())]
    assert named == ["config.py"]


def test_the_successors_get_the_parameters_they_accept():
    from openai_quick import quick_params

    assert quick_params(60, 0.3, "gpt-4o-mini") == {"model": "gpt-4o-mini", "max_tokens": 60, "temperature": 0.3}
    new = quick_params(60, 0.3, "gpt-6-luna")
    assert new["reasoning_effort"] == "none" and new["max_completion_tokens"] > 60
    assert "temperature" not in new and "max_tokens" not in new
