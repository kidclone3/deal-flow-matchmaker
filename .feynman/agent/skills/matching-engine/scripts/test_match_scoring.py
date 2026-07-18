"""Tests for match_scoring — the pure, explainable scorer."""

from __future__ import annotations

import match_scoring as ms


# --- diminishing returns ------------------------------------------------------

def test_diminishing_is_zero_at_zero():
    assert ms.diminishing(0) == 0.0


def test_diminishing_grows_but_each_step_shrinks():
    d = [ms.diminishing(n) for n in range(1, 6)]
    # strictly increasing overall
    assert d == sorted(d)
    # but the marginal gain shrinks each step (that's the whole point)
    steps = [d[i] - d[i - 1] for i in range(1, len(d))]
    assert steps == sorted(steps, reverse=True)


def test_breadth_is_not_linear():
    # matching 4 sectors must be worth LESS than 2x matching 2
    assert ms.diminishing(4) < 2 * ms.diminishing(2)


# --- freshness delta ----------------------------------------------------------

def test_freshness_neutral_at_mid_health():
    assert ms.freshness_delta(ms.FRESHNESS_NEUTRAL) == 0.0


def test_freshness_missing_is_neutral_not_penalty():
    assert ms.freshness_delta(None) == 0.0


def test_freshness_is_capped_both_directions():
    assert ms.freshness_delta(100.0) == ms.FRESHNESS_CAP
    assert ms.freshness_delta(0.0) == -ms.FRESHNESS_CAP
    # extreme / out-of-range values still clamp
    assert ms.freshness_delta(9999.0) == ms.FRESHNESS_CAP
    assert ms.freshness_delta(-9999.0) == -ms.FRESHNESS_CAP


# --- score_match --------------------------------------------------------------

def _needs():
    return {"sector_tags": ["fintech", "saas"], "capability_tags": ["gtm"]}


def test_every_match_has_at_least_one_reason():
    # even a total non-match must explain itself
    cand = {"id": "p1", "sector_tags": ["mining"], "capability_tags": []}
    res = ms.score_match(cand, _needs())
    assert res["reasons"]
    assert any("No direct sector overlap" in r for r in res["reasons"])


def test_sector_hit_reported_and_scored():
    cand = {"id": "p1", "sector_tags": ["fintech"], "capability_tags": []}
    res = ms.score_match(cand, _needs())
    assert res["score"] > 0
    assert any("target sector" in r.lower() for r in res["reasons"])


def test_case_insensitive_overlap():
    cand = {"id": "p1", "sector_tags": ["FinTech", " SaaS "], "capability_tags": []}
    res = ms.score_match(cand, _needs())
    # both sectors should count despite casing / whitespace
    assert any("Matches 2" in r for r in res["reasons"])


def test_capability_overlap_adds_score_and_reason():
    base = {"id": "p1", "sector_tags": ["fintech"], "capability_tags": []}
    withcap = {"id": "p2", "sector_tags": ["fintech"], "capability_tags": ["gtm"]}
    lo = ms.score_match(base, _needs())["score"]
    hi = ms.score_match(withcap, _needs())["score"]
    assert hi > lo
    assert any("capabilit" in r.lower() for r in ms.score_match(withcap, _needs())["reasons"])


def test_specialist_beats_generalist_on_same_hits():
    needs = {"sector_tags": ["fintech"], "capability_tags": []}
    specialist = {"id": "spec", "sector_tags": ["fintech"]}
    generalist = {"id": "gen", "sector_tags": ["fintech"] + [f"x{i}" for i in range(19)]}
    s = ms.score_match(specialist, needs)
    g = ms.score_match(generalist, needs)
    assert s["score"] > g["score"]
    assert any("Specialist" in r for r in s["reasons"])


def test_wildcard_matches_but_ranks_below_real_match():
    needs = {"sector_tags": ["fintech"], "capability_tags": []}
    wildcard = {"id": "wild", "sector_tags": [], "sector_agnostic": True}
    real = {"id": "real", "sector_tags": ["fintech"]}
    w = ms.score_match(wildcard, needs)
    r = ms.score_match(real, needs)
    assert w["score"] > 0  # still a candidate
    assert r["score"] > w["score"]  # but never outranks a genuine match
    assert any("agnostic" in x.lower() for x in w["reasons"])


def test_wildcard_specialist_bonus_is_reduced():
    # a wildcard that also happens to list the sector gets a smaller bonus
    needs = {"sector_tags": ["fintech"], "capability_tags": []}
    plain = {"id": "plain", "sector_tags": ["fintech"]}
    wild = {"id": "wild", "sector_tags": ["fintech"], "sector_agnostic": True}
    assert ms.score_match(plain, needs)["score"] > ms.score_match(wild, needs)["score"]


def test_freshness_shifts_score_within_cap():
    needs = {"sector_tags": ["fintech"], "capability_tags": []}
    fresh = {"id": "f", "sector_tags": ["fintech"], "data_health": 100}
    stale = {"id": "s", "sector_tags": ["fintech"], "data_health": 0}
    diff = ms.score_match(fresh, needs)["score"] - ms.score_match(stale, needs)["score"]
    # the gap is exactly two caps and no more — freshness can't dominate fit
    assert abs(diff - 2 * ms.FRESHNESS_CAP) < 1e-9


# --- rank ---------------------------------------------------------------------

def test_rank_orders_desc_by_score():
    needs = {"sector_tags": ["fintech", "saas"], "capability_tags": ["gtm"]}
    cands = [
        {"id": "weak", "sector_tags": ["mining"]},
        {"id": "strong", "sector_tags": ["fintech", "saas"], "capability_tags": ["gtm"]},
        {"id": "mid", "sector_tags": ["fintech"]},
    ]
    ordered = [r["id"] for r in ms.rank(cands, needs)]
    assert ordered == ["strong", "mid", "weak"]


def test_rank_tie_break_is_deterministic_by_id():
    needs = {"sector_tags": ["fintech"], "capability_tags": []}
    # identical scores -> id ascending, regardless of input order
    cands = [
        {"id": "zeta", "sector_tags": ["fintech"]},
        {"id": "alpha", "sector_tags": ["fintech"]},
    ]
    assert [r["id"] for r in ms.rank(cands, needs)] == ["alpha", "zeta"]
    assert [r["id"] for r in ms.rank(list(reversed(cands)), needs)] == ["alpha", "zeta"]


def test_rank_is_a_pure_function_no_input_mutation():
    needs = {"sector_tags": ["fintech"], "capability_tags": []}
    cands = [{"id": "a", "sector_tags": ["fintech"]}]
    snapshot = [dict(c) for c in cands]
    ms.rank(cands, needs)
    assert cands == snapshot
