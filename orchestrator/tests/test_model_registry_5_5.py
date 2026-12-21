"""Sonnet 5.5 / Haiku 5.5 registry entries: validation, context window, pricing.

Neither id resolves correctly through resolve_pricing's suffix-strip
fallback (claude-sonnet-5-5 -> claude-sonnet-5 with a $0.20 cache read;
claude-haiku-5-5 -> no "claude-haiku-5" entry -> DEFAULT_PRICING $3/$15),
so both need explicit entries. The expected costs below are the `costUSD`
Claude Code v2.1.354 reported for real one-turn `claude -p` runs with
exactly these usage numbers.
"""
from __future__ import annotations

import pytest

from config import VALID_MODELS
from context.constants import MODEL_LIMITS
from context.pricing import PRICING, compute_cost, resolve_pricing

NEW_MODELS = ("claude-sonnet-5-5", "claude-haiku-5-5")


@pytest.mark.parametrize("model", NEW_MODELS)
def test_new_models_are_valid(model):
    assert model in VALID_MODELS


@pytest.mark.parametrize("model", NEW_MODELS)
def test_new_models_have_1m_context(model):
    assert MODEL_LIMITS[model] == 1_000_000


@pytest.mark.parametrize("model", NEW_MODELS)
def test_new_models_have_explicit_pricing(model):
    assert resolve_pricing(model) is PRICING[model]


def test_sonnet_55_rates():
    assert resolve_pricing("claude-sonnet-5-5") == {
        "input": 2.00, "cache_create_5m": 2.50, "cache_create_1h": 4.00,
        "cache_read": 0.10, "output": 10.00,
    }


def test_haiku_55_base_tier_rates():
    """Prompts up to 100K tokens. Over that the API bills 5x per request,
    which compute_cost cannot see from session sums (see pricing.py)."""
    assert resolve_pricing("claude-haiku-5-5") == {
        "input": 0.10, "cache_create_5m": 0.125, "cache_create_1h": 0.20,
        "cache_read": 0.01, "output": 0.50,
    }


@pytest.mark.parametrize("model,cache_read,cache_1h,expected_usd", [
    ("claude-sonnet-5-5", 11_901, 15_478, 0.0631461),
    # 28,204-token prompt: under the 100K line, so the base tier applies.
    ("claude-haiku-5-5", 11_901, 16_301, 0.00338141),
])
def test_cost_matches_claude_code_reported_cost(model, cache_read, cache_1h, expected_usd):
    usage = {
        "input_tokens": 2,
        "output_tokens": 4,
        "cache_read_input_tokens": cache_read,
        "cache_creation_5m_tokens": 0,
        "cache_creation_1h_tokens": cache_1h,
    }
    assert compute_cost(usage, model) == pytest.approx(expected_usd, abs=1e-9)
