#!/usr/bin/env python3
"""Pure, explainable match scorer for the Deal-flow Matchmaker.

Given a startup's *needs* (target sector tags, wanted capabilities) and a slate
of candidate partner rows (corporations / universities / research institutions /
investors), produce a deterministic score plus a human-readable ``reasons`` list
for *every* candidate — including the ones that score poorly.

Design provenance: MES's ``matchScoring.ts`` (see the matching-engine SKILL.md,
pattern doc §1.3). The three ideas worth stealing verbatim:

  * diminishing returns on breadth — matching 5 sectors is not 5x matching 2;
  * a specialist bonus — a focused partner beats a scattershot generalist, and a
    ``sector_agnostic`` wildcard earns only a fraction of that bonus;
  * a capped freshness delta — stale records lose a little, fresh ones gain a
    little, but freshness can never dominate genuine fit.

Everything here is a pure function of its inputs so it can be unit-tested in
isolation. The LLM (elsewhere) decides *what to say*; this module decides the
*order*.

Runnable:  ``python match_scoring.py slate.json``  (see ``--help``)
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

# --- tunables (kept as module constants so tests can reason about them) -------

SECTOR_UNIT = 10.0          # value of the first matched sector tag
CAPABILITY_UNIT = 6.0       # value of the first matched capability tag
SPECIALIST_WEIGHT = 5.0     # max bonus for a perfectly-focused specialist
WILDCARD_FOCUS_FACTOR = 0.3  # a sector_agnostic wildcard earns only this share
FRESHNESS_CAP = 1.5         # freshness delta is clamped to +/- this
FRESHNESS_NEUTRAL = 50.0    # data-health score at which freshness is neutral
FRESHNESS_SCALE = 50.0      # health points that move the delta by one cap unit


def diminishing(n: int) -> float:
    """Harmonic-style diminishing returns: 0, 1, 1.5, 1.833, 2.083, ...

    Each additional match is worth less than the last, so breadth cannot be
    farmed for score. ``n`` is a count of matched tags (>= 0).
    """
    if n <= 0:
        return 0.0
    return sum(1.0 / i for i in range(1, n + 1))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _overlap(a: list[str] | None, b: list[str] | None) -> list[str]:
    """Case-insensitive, order-preserving intersection of two tag lists.

    Order follows ``a`` (the needs) so reason strings read predictably.
    Matching on a normalised form guards against the tag-drift gotcha
    (pattern doc §1.2) at the edge — but the real defence is a closed,
    coverage-tested vocabulary (see coverage_check.py).
    """
    if not a or not b:
        return []
    b_norm = {t.strip().casefold() for t in b}
    seen: set[str] = set()
    out: list[str] = []
    for tag in a:
        key = tag.strip().casefold()
        if key in b_norm and key not in seen:
            seen.add(key)
            out.append(tag)
    return out


def freshness_delta(data_health: float | None) -> float:
    """Capped, neutral-at-mid freshness adjustment.

    ``data_health`` is a 0-100 confidence in how current the partner record is.
    Returns 0.0 when absent (a missing signal must not be a penalty).
    """
    if data_health is None:
        return 0.0
    raw = (float(data_health) - FRESHNESS_NEUTRAL) / FRESHNESS_SCALE * FRESHNESS_CAP
    return _clamp(raw, -FRESHNESS_CAP, FRESHNESS_CAP)


def score_match(candidate: dict[str, Any], needs: dict[str, Any]) -> dict[str, Any]:
    """Score one candidate against the startup's needs.

    Returns a dict: ``{"id", "name", "score", "reasons": [...]}``. ``reasons`` is
    never empty — a poor match still explains itself, which is what lets you tell
    a founder *why* a partner was or was not surfaced.
    """
    reasons: list[str] = []

    need_sectors = needs.get("sector_tags") or []
    need_caps = needs.get("capability_tags") or []
    cand_sectors = candidate.get("sector_tags") or []
    cand_caps = candidate.get("capability_tags") or []
    is_wildcard = bool(candidate.get("sector_agnostic"))

    # --- sector overlap with diminishing returns ---------------------------
    sector_hits = _overlap(need_sectors, cand_sectors)
    n_sectors = len(sector_hits)
    if is_wildcard and n_sectors == 0 and need_sectors:
        # A wildcard opts into every sector; treat it as a single soft match so
        # it stays a candidate but never outranks a real sector specialist.
        sector_score = SECTOR_UNIT * diminishing(1) * WILDCARD_FOCUS_FACTOR
        reasons.append("Sector-agnostic partner — open to your sector")
    else:
        sector_score = SECTOR_UNIT * diminishing(n_sectors)
        if n_sectors:
            reasons.append(
                f"Matches {n_sectors} of your target "
                f"{'sector' if n_sectors == 1 else 'sectors'}: "
                + ", ".join(sector_hits)
            )
        else:
            reasons.append("No direct sector overlap")

    # --- capability overlap (also diminishing) -----------------------------
    cap_hits = _overlap(need_caps, cand_caps)
    n_caps = len(cap_hits)
    cap_score = CAPABILITY_UNIT * diminishing(n_caps)
    if n_caps:
        reasons.append(
            f"Covers {n_caps} needed "
            f"{'capability' if n_caps == 1 else 'capabilities'}: "
            + ", ".join(cap_hits)
        )

    # --- specialist bonus ---------------------------------------------------
    # Focus = share of the candidate's own sector tags that are on-target. A
    # partner listing exactly your sector scores higher than one that lists 20.
    total_cand_sectors = len({t.strip().casefold() for t in cand_sectors})
    if total_cand_sectors and n_sectors:
        focus = n_sectors / total_cand_sectors
        bonus = SPECIALIST_WEIGHT * focus
        if is_wildcard:
            bonus *= WILDCARD_FOCUS_FACTOR
        if focus >= 0.6 and not is_wildcard:
            reasons.append("Specialist — tightly focused on your target sectors")
    else:
        bonus = 0.0
    specialist_bonus = bonus

    # --- freshness delta ----------------------------------------------------
    fresh = freshness_delta(candidate.get("data_health"))
    if fresh >= 1.0:
        reasons.append("Recently verified partner record")
    elif fresh <= -1.0:
        reasons.append("Stale partner record — confirm details before outreach")

    score = sector_score + cap_score + specialist_bonus + fresh
    return {
        "id": candidate.get("id"),
        "name": candidate.get("name", candidate.get("id")),
        "score": round(score, 4),
        "reasons": reasons,
    }


def rank(candidates: list[dict[str, Any]], needs: dict[str, Any]) -> list[dict[str, Any]]:
    """Score every candidate and return them ordered best-first.

    Tie-break is deterministic: equal scores fall back to ``id`` ascending, so
    the same input always yields the same order (important for reproducible
    outreach slates and for tests).
    """
    scored = [score_match(c, needs) for c in candidates]
    scored.sort(key=lambda r: (-r["score"], str(r["id"])))
    return scored


# --- CLI ----------------------------------------------------------------------

def _run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rank candidate partners against a startup's needs, with reasons."
    )
    parser.add_argument(
        "slate",
        help='JSON file: {"needs": {...}, "candidates": [ {...}, ... ]}',
    )
    parser.add_argument(
        "--json", action="store_true", help="emit ranked results as JSON"
    )
    args = parser.parse_args(argv)

    with open(args.slate, encoding="utf-8") as fh:
        payload = json.load(fh)

    needs = payload.get("needs", {})
    candidates = payload.get("candidates", [])
    results = rank(candidates, needs)

    if args.json:
        print(json.dumps(results, indent=2))
        return 0

    for i, r in enumerate(results, 1):
        print(f"{i}. {r['name']}  (score {r['score']})")
        for reason in r["reasons"]:
            print(f"     - {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(_run_cli())
