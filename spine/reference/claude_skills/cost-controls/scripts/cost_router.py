#!/usr/bin/env python3
"""Deterministic cost-control helpers for the Deal-flow Matchmaker.

Four small, pure decisions that must be *exact* — so they live in tested Python
rather than a prompt. The LLM decides what to say; this module decides which
model gets the job, how long the cheap answer is cached, whether that cache
entry has gone stale, and whether generated prose stayed inside its word budget.

Design provenance: MES's ``resolveSectionModel`` (per-section model routing),
its Firecrawl scrape cache with asymmetric TTLs, and the prompt word-budget
convention used instead of ``max_tokens``. See the cost-controls SKILL.md and
pattern doc §7.

Everything is a pure function of its inputs. Runnable as a CLI for spot checks
(``python cost_router.py --help``).
"""

from __future__ import annotations

import argparse
import re
import sys

# --- defaults (module constants so tests can reason about them) ---------------

OK_TTL_S = 14 * 86400        # good scrape/enrichment results cache for 14 days
NEGATIVE_TTL_S = 86400       # a miss/error caches only 1 day, so a transiently
#                              down source is retried soon rather than pinned bad


def resolve_model(
    task_override: str | None,
    env_default: str | None,
    cheap_default: str,
) -> str:
    """Pick the model for one task via an explicit resolution order.

    Precedence, first non-empty wins:

      1. ``task_override`` — an explicit per-task choice (e.g. "this is a
         high-value corporate partner, escalate to the strong model").
      2. ``env_default`` — the deployment-wide default an operator has set.
      3. ``cheap_default`` — the routine, always-safe fallback.

    Routing every task through the cheap default *unless* something upstream
    asked for more keeps spend proportional to value. If callers could reach
    the strong model by accident (no explicit order), the cheap path stops
    being the default and the bill quietly climbs — the whole point of routing
    is that escalation is a deliberate, visible act.

    A whitespace-only or empty string counts as "unset" so a blank env var
    does not silently win over the cheap default.
    """
    for candidate in (task_override, env_default):
        if candidate is not None and str(candidate).strip():
            return str(candidate).strip()
    if not cheap_default or not str(cheap_default).strip():
        raise ValueError("cheap_default must be a non-empty model id")
    return str(cheap_default).strip()


def cache_ttl(
    result_ok: bool,
    ok_ttl_s: int = OK_TTL_S,
    negative_ttl_s: int = NEGATIVE_TTL_S,
) -> int:
    """Return the cache TTL (seconds) for a scrape/enrichment result.

    Asymmetric on purpose: a *good* result is stable, so cache it long
    (default 14 days) and avoid re-paying for the same scrape. A *negative*
    result — a miss, an error, an empty page — caches only briefly (default
    1 day) because the source may simply have been down; a long negative TTL
    would pin a partner as "unenrichable" for a fortnight over a blip.
    """
    ttl = ok_ttl_s if result_ok else negative_ttl_s
    if ttl < 0:
        raise ValueError("TTL must be non-negative")
    return int(ttl)


def is_stale(cached_at: float, ttl_s: int, now: float) -> bool:
    """True when a cache entry has outlived its TTL and must be refetched.

    Boundary rule: an entry is fresh right up to and including the instant it
    expires (``now == cached_at + ttl_s`` is still fresh); it is stale one tick
    later. Pinning the boundary explicitly keeps the two callers that check it
    (read path and reaper) from disagreeing by a second.
    """
    if ttl_s < 0:
        raise ValueError("ttl_s must be non-negative")
    if now < cached_at:
        # Clock skew or a future timestamp — treat as fresh, never as a reason
        # to hammer the source.
        return False
    return (now - cached_at) > ttl_s


_WORD_RE = re.compile(r"\S+")


def count_words(text: str) -> int:
    """Whitespace-delimited word count (any run of non-space is one word)."""
    if not text:
        return 0
    return len(_WORD_RE.findall(text))


def word_budget_ok(text: str, max_words: int) -> bool:
    """True when ``text`` is within ``max_words``.

    Length is governed by a *word budget in the prompt*, not by ``max_tokens``:
    a token cap truncates mid-sentence and ships a mangled email or half a
    match rationale. Instead the prompt asks for "~250-550 words, never exceed
    ~800" and this check confirms the model obeyed — an over-budget draft is
    regenerated (or flagged), never silently cut. ``max_words`` is inclusive.
    """
    if max_words < 0:
        raise ValueError("max_words must be non-negative")
    return count_words(text) <= max_words


# --- CLI ----------------------------------------------------------------------

def _run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic cost-control helpers (model routing, cache TTLs, word budgets)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_model = sub.add_parser("resolve-model", help="pick a model via the resolution order")
    p_model.add_argument("--task-override", default=None)
    p_model.add_argument("--env-default", default=None)
    p_model.add_argument("--cheap-default", required=True)

    p_ttl = sub.add_parser("cache-ttl", help="TTL in seconds for a result")
    p_ttl.add_argument("--ok", dest="ok", action="store_true", help="result was good")
    p_ttl.add_argument("--negative", dest="ok", action="store_false", help="result was a miss/error")
    p_ttl.set_defaults(ok=True)

    p_stale = sub.add_parser("is-stale", help="is a cache entry stale?")
    p_stale.add_argument("--cached-at", type=float, required=True)
    p_stale.add_argument("--ttl", type=int, required=True)
    p_stale.add_argument("--now", type=float, required=True)

    p_budget = sub.add_parser("word-budget", help="does text fit the word budget?")
    p_budget.add_argument("--max-words", type=int, required=True)
    p_budget.add_argument("text", help="text to measure (use - to read stdin)")

    args = parser.parse_args(argv)

    if args.cmd == "resolve-model":
        print(resolve_model(args.task_override, args.env_default, args.cheap_default))
    elif args.cmd == "cache-ttl":
        print(cache_ttl(args.ok))
    elif args.cmd == "is-stale":
        print("stale" if is_stale(args.cached_at, args.ttl, args.now) else "fresh")
    elif args.cmd == "word-budget":
        text = sys.stdin.read() if args.text == "-" else args.text
        n = count_words(text)
        ok = word_budget_ok(text, args.max_words)
        print(f"{n} words — {'ok' if ok else 'over budget'} (limit {args.max_words})")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(_run_cli())
