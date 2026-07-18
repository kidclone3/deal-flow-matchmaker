#!/usr/bin/env python3
"""Pure state machine for the Deal-flow Matchmaker outreach funnel.

The outreach funnel is an activity-event backbone: every connection between a
startup and a partner (corporation, university, research institution, investor)
moves through a small set of states, and *every* transition is meant to append
an event row so the pipeline is auditable for free.

This module owns the *rules* of that machine — which transitions are legal, what
counts as terminal, and how re-applying the same terminal transition stays a
no-op instead of an error. The LLM drafts the outreach message; deterministic
code like this owns the state. Keep it pure so the funnel logic can be tested in
isolation and reused by any datastore/runtime (Postgres+RLS/Deno in the
provenance codebase, but nothing here requires that).

Runnable as a CLI:

    python outreach_state_machine.py --path drafted sent replied scheduled
    python outreach_state_machine.py --key startup_42 partner_7
    python outreach_state_machine.py --help
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Iterable, NamedTuple


# --- States -----------------------------------------------------------------
# A fresh outreach row is created already in `drafted` (mirrors "row pre-created
# as processing" in the provenance matcher), so an empty event log *means*
# drafted rather than some null pre-state.
INITIAL_STATE = "drafted"

STATES = frozenset(
    {
        "drafted",    # grounded message drafted, awaiting approval/send
        "sent",       # delivered to the partner
        "replied",    # partner responded positively — hand off to scheduler
        "scheduled",  # meeting booked (terminal, success)
        "declined",   # partner said no (terminal)
        "no_reply",   # lapsed with no response (terminal)
        "failed",     # a step died mid-flight; the reaper set this (recoverable)
    }
)

# Terminal states have no meaningful next step. `failed` is deliberately NOT
# terminal: the reaper flips a stuck job to `failed`, and the retry affordance
# resumes it from a fresh draft (resume-from-artifact) — so `failed` keeps one
# outgoing edge back to `drafted`.
TERMINAL_STATES = frozenset({"scheduled", "declined", "no_reply"})

# The allowed edges. Read this as "from -> {legal nexts}". Anything not listed
# is an illegal jump and `apply` rejects it loudly rather than silently.
_TRANSITIONS: dict[str, frozenset[str]] = {
    "drafted": frozenset({"sent", "failed"}),
    "sent": frozenset({"replied", "no_reply", "declined", "failed"}),
    "replied": frozenset({"scheduled", "declined", "failed"}),
    "scheduled": frozenset(),
    "declined": frozenset(),
    "no_reply": frozenset(),
    "failed": frozenset({"drafted"}),  # retry resumes from a fresh draft
}


class Transition(NamedTuple):
    """One edge in the funnel. `src`/`dst` document intent; `apply` validates
    `dst` against the log's actual current state so a stale `src` can't sneak an
    illegal move through."""

    src: str
    dst: str


class Event(NamedTuple):
    """One row on the activity-event backbone: the state reached plus an
    optional human label (e.g. the webhook/callback that caused it)."""

    state: str
    label: str = ""


@dataclass
class IllegalTransition(Exception):
    """Raised when a transition is not a legal edge from the current state."""

    current: str
    attempted: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"illegal transition: {self.current!r} -> {self.attempted!r}"


# --- Core rules -------------------------------------------------------------
def is_terminal(state: str) -> bool:
    """True if the state has no forward progress left (success or dead-end)."""
    return state in TERMINAL_STATES


def can_transition(cur: str, nxt: str) -> bool:
    """Is `cur -> nxt` a legal edge? Unknown states are never legal."""
    if cur not in STATES or nxt not in STATES:
        return False
    return nxt in _TRANSITIONS.get(cur, frozenset())


def current_state(event_log: Iterable[Event]) -> str:
    """The state the funnel is in: the last event's state, or the implicit
    `drafted` if the log is empty (the row is created already drafted)."""
    last = INITIAL_STATE
    for ev in event_log:
        last = ev.state
    return last


def apply(event_log: list[Event], transition: Transition, label: str = "") -> list[Event]:
    """Apply `transition` to `event_log`, returning a NEW log (pure — the input
    is not mutated).

    Three behaviours, in priority order:

    1. **Idempotent terminal re-apply is a no-op.** If the funnel already sits in
       the terminal state this transition targets, we return the log unchanged
       rather than raising or appending a duplicate. This is the claim-first
       webhook/callback discipline (pain #7): a second "meeting booked" callback,
       or a retried delivery of the same event, must not error or double-write.
    2. **Illegal jumps raise `IllegalTransition`.** Every changed row must trace
       to a legal edge; a silent accept would let the pipeline lie about where a
       deal actually is.
    3. **Legal move appends an event** recording the new state.
    """
    current = current_state(event_log)

    # (1) Idempotent terminal re-apply — already there, nothing to do.
    if transition.dst == current and is_terminal(current):
        return list(event_log)

    # (2) Reject illegal edges from the *actual* current state.
    if not can_transition(current, transition.dst):
        raise IllegalTransition(current, transition.dst)

    # (3) Append the new activity-event row.
    return list(event_log) + [Event(state=transition.dst, label=label or transition.dst)]


# --- Uniqueness gate --------------------------------------------------------
def outreach_key(startup_id: str, partner_id: str) -> str:
    """Stable key for the "one active outreach per (startup, partner)" gate.

    In the datastore this backs a unique constraint so the INSERT itself is the
    concurrency gate: on conflict you return the race winner rather than opening
    a duplicate thread to the same partner. The key must be deterministic and
    order-sensitive (startup and partner are not interchangeable), so this helper
    is the single source of truth for how it's composed — never hand-format it at
    call sites, or two spellings will defeat the constraint."""
    return f"outreach:{startup_id}:{partner_id}"


# --- CLI --------------------------------------------------------------------
def _validate_path(states: list[str]) -> tuple[bool, str]:
    """Replay a state path through `apply`, reporting the first illegal edge."""
    if not states:
        return False, "empty path"
    log: list[Event] = []
    # Seed the log at the first named state only if it's the initial state;
    # otherwise treat the path as a sequence of destinations from `drafted`.
    if states[0] != INITIAL_STATE:
        return False, f"path must start at {INITIAL_STATE!r}, got {states[0]!r}"
    for nxt in states[1:]:
        cur = current_state(log)
        try:
            log = apply(log, Transition(cur, nxt))
        except IllegalTransition as exc:
            return False, str(exc)
    return True, " -> ".join(states)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deal-flow Matchmaker outreach funnel state machine.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--path",
        nargs="+",
        metavar="STATE",
        help="validate a state sequence, e.g. --path drafted sent replied scheduled",
    )
    group.add_argument(
        "--key",
        nargs=2,
        metavar=("STARTUP_ID", "PARTNER_ID"),
        help="print the stable outreach key for the uniqueness gate",
    )
    group.add_argument(
        "--states",
        action="store_true",
        help="list all states and mark terminals",
    )
    args = parser.parse_args(argv)

    if args.key:
        print(outreach_key(args.key[0], args.key[1]))
        return 0

    if args.states:
        for s in sorted(STATES):
            tag = " (terminal)" if is_terminal(s) else ""
            print(f"{s}{tag}")
        return 0

    ok, msg = _validate_path(args.path)
    print(("OK: " if ok else "ILLEGAL: ") + msg)
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
