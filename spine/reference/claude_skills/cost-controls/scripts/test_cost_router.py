"""Tests for cost_router — model resolution, cache TTLs, staleness, word budgets."""

from __future__ import annotations

import pytest

from cost_router import (
    NEGATIVE_TTL_S,
    OK_TTL_S,
    cache_ttl,
    count_words,
    is_stale,
    resolve_model,
    word_budget_ok,
)


# --- resolve_model: each branch of the resolution order -----------------------

def test_task_override_wins():
    assert resolve_model("strong-model", "env-model", "cheap-model") == "strong-model"


def test_env_default_wins_when_no_override():
    assert resolve_model(None, "env-model", "cheap-model") == "env-model"


def test_cheap_default_is_the_fallback():
    assert resolve_model(None, None, "cheap-model") == "cheap-model"


def test_blank_override_and_env_fall_through_to_cheap():
    # A whitespace-only value counts as unset, so a blank env var cannot
    # silently outrank the cheap default.
    assert resolve_model("   ", "", "cheap-model") == "cheap-model"


def test_values_are_stripped():
    assert resolve_model("  strong-model  ", None, "cheap") == "strong-model"


def test_empty_cheap_default_is_an_error():
    with pytest.raises(ValueError):
        resolve_model(None, None, "  ")


# --- cache_ttl: ok vs negative asymmetry --------------------------------------

def test_ok_result_gets_long_ttl():
    assert cache_ttl(True) == OK_TTL_S == 14 * 86400


def test_negative_result_gets_short_ttl():
    assert cache_ttl(False) == NEGATIVE_TTL_S == 86400


def test_negative_ttl_is_shorter_than_ok_ttl():
    # The whole point: a transient miss must expire sooner than a good result.
    assert cache_ttl(False) < cache_ttl(True)


def test_custom_ttls_respected():
    assert cache_ttl(True, ok_ttl_s=100, negative_ttl_s=5) == 100
    assert cache_ttl(False, ok_ttl_s=100, negative_ttl_s=5) == 5


def test_negative_ttl_value_rejected():
    with pytest.raises(ValueError):
        cache_ttl(True, ok_ttl_s=-1)


# --- is_stale: the boundary --------------------------------------------------

def test_fresh_before_ttl():
    assert is_stale(cached_at=1000.0, ttl_s=100, now=1050.0) is False


def test_fresh_exactly_at_boundary():
    # now == cached_at + ttl_s is still fresh (inclusive).
    assert is_stale(cached_at=1000.0, ttl_s=100, now=1100.0) is False


def test_stale_one_tick_past_boundary():
    assert is_stale(cached_at=1000.0, ttl_s=100, now=1100.001) is True


def test_future_timestamp_is_treated_as_fresh():
    # Clock skew must never be a reason to re-hit the source.
    assert is_stale(cached_at=2000.0, ttl_s=100, now=1000.0) is False


def test_zero_ttl_is_stale_immediately_after():
    assert is_stale(cached_at=1000.0, ttl_s=0, now=1000.0) is False
    assert is_stale(cached_at=1000.0, ttl_s=0, now=1000.5) is True


def test_negative_ttl_arg_rejected():
    with pytest.raises(ValueError):
        is_stale(cached_at=0.0, ttl_s=-1, now=1.0)


# --- word_budget_ok: pass / fail ---------------------------------------------

def test_within_budget_passes():
    assert word_budget_ok("one two three", max_words=5) is True


def test_exactly_at_budget_passes():
    # Inclusive limit — governed by a prompt word-budget, not a hard token cap.
    assert word_budget_ok("one two three", max_words=3) is True


def test_over_budget_fails():
    assert word_budget_ok("one two three four", max_words=3) is False


def test_empty_text_is_within_any_budget():
    assert word_budget_ok("", max_words=0) is True


def test_whitespace_runs_count_as_single_separator():
    assert count_words("  personalised   outreach\n\ndraft ") == 3


def test_negative_max_words_rejected():
    with pytest.raises(ValueError):
        word_budget_ok("x", max_words=-1)
