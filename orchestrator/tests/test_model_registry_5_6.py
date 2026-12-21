"""Opus 5.6 / Sonnet 5.6 registry entries: validation, context window, pricing.

Both ids would mis-price through resolve_pricing's suffix-strip fallback
(claude-opus-5-6 -> claude-opus-5 at $5/$25; claude-sonnet-5-6 ->
claude-sonnet-5 at a $0.20 cache read), so they need explicit entries.
The expected costs below are the `costUSD` Claude Code v2.1.354 reported
for real one-turn `claude -p` runs with exactly these usage numbers.
"""
from __future__ import annotations

import pytest

from config import DEFAULT_CLAUDE_MODEL, VALID_MODELS
from context.constants import MODEL_LIMITS
from context.pricing import PRICING, compute_cost, resolve_pricing

NEW_MODELS = ("claude-opus-5-6", "claude-sonnet-5-6")


@pytest.mark.parametrize("model", NEW_MODELS)
def test_new_models_are_valid(model):
    assert model in VALID_MODELS


def test_default_model_is_opus_56_and_valid():
    assert DEFAULT_CLAUDE_MODEL == "claude-opus-5-6"
    assert DEFAULT_CLAUDE_MODEL in VALID_MODELS


@pytest.mark.parametrize("model", NEW_MODELS)
def test_new_models_have_1m_context(model):
    assert MODEL_LIMITS[model] == 1_000_000


@pytest.mark.parametrize("model", NEW_MODELS)
def test_new_models_have_explicit_pricing(model):
    # Explicit entry, not the suffix-strip fallback.
    assert resolve_pricing(model) is PRICING[model]


def test_opus_56_rates():
    p = resolve_pricing("claude-opus-5-6")
    assert p == {"input": 4.00, "cache_create_5m": 5.00, "cache_create_1h": 8.00,
                 "cache_read": 0.20, "output": 20.00}


def test_sonnet_56_rates():
    p = resolve_pricing("claude-sonnet-5-6")
    assert p == {"input": 2.00, "cache_create_5m": 2.50, "cache_create_1h": 4.00,
                 "cache_read": 0.10, "output": 10.00}


@pytest.mark.parametrize("model,cache_1h,expected_usd", [
    ("claude-opus-5-6", 15_756, 0.128516),
    ("claude-sonnet-5-6", 16_105, 0.065654),
])
def test_cost_matches_claude_code_reported_cost(model, cache_1h, expected_usd):
    usage = {
        "input_tokens": 2,
        "output_tokens": 4,
        "cache_read_input_tokens": 11_900,
        "cache_creation_5m_tokens": 0,
        "cache_creation_1h_tokens": cache_1h,
    }
    assert compute_cost(usage, model) == pytest.approx(expected_usd, abs=1e-9)
