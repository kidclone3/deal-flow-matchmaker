"""Deterministic booking state machine for the Deal-flow Matchmaker scheduler.

A scheduled meeting is its own tiny state machine, separate from the outreach funnel
that feeds it. The LLM never decides state — it drafts the message that carries a
proposal; the transitions here are pure code, so a retry, a duplicate calendar
webhook, or a double-click can't corrupt the deal-flow record.

States
------
- ``proposed``  — slots offered to the startup, awaiting their pick
- ``confirmed`` — startup picked a slot; awaiting calendar creation
- ``booked``    — calendar event created (terminal, success)
- ``rejected``  — startup declined / no suitable slot (terminal)
- ``expired``   — no confirmation before the proposal's TTL (terminal)

Idempotency is the whole point. Re-confirming the *same* slot, or replaying a
"booked" event, is a no-op — not an error and not a second booking. That mirrors the
webhook claim-first discipline in the pattern doc (§6.1): the safe operation on a
retry is "do nothing and report success", never "act twice".

Importable (``can_transition``, ``apply_transition``, ``confirm_slot``) and runnable:

    python booking.py --help
"""

from __future__ import annotations

import argparse
import sys

STATES = ("proposed", "confirmed", "booked", "rejected", "expired")
TERMINAL = ("booked", "rejected", "expired")

# Directed edges of the machine. Idempotent self-loops (X -> X) are handled
# separately in can_transition so every state can safely absorb a replay.
_ALLOWED: dict[str, set[str]] = {
    "proposed": {"confirmed", "rejected", "expired"},
    "confirmed": {"booked", "rejected", "expired"},
    "booked": set(),
    "rejected": set(),
    "expired": set(),
}


def can_transition(cur: str, nxt: str) -> bool:
    """True if moving from ``cur`` to ``nxt`` is legal.

    A self-transition (``cur == nxt``) is always legal for a known state: it is the
    idempotent no-op that makes replays safe. Terminal states accept only their own
    self-loop — once booked/rejected/expired, the record is frozen except for
    harmless replays of that same terminal event.
    """
    if cur not in STATES or nxt not in STATES:
        raise ValueError(f"unknown state(s): {cur!r} -> {nxt!r}")
    if cur == nxt:
        return True
    return nxt in _ALLOWED[cur]


def apply_transition(cur: str, nxt: str) -> tuple[str, bool]:
    """Apply a transition, returning ``(new_state, changed)``.

    ``changed`` is False for an idempotent no-op (``cur == nxt``) so callers can skip
    the write and any downstream side effect (a second Slack ping, a duplicate
    calendar invite). Raises on an illegal transition rather than silently ignoring
    it — an illegal move is a bug, not a replay.
    """
    if not can_transition(cur, nxt):
        raise ValueError(f"illegal transition: {cur} -> {nxt}")
    return nxt, (cur != nxt)


def confirm_slot(cur_state: str, confirmed_slot_id: str | None, requested_slot_id: str) -> tuple[str, str, bool]:
    """Confirm a proposed slot; enforce one confirmed booking per connection.

    Deterministic guard behind "book a meeting":

    - From ``proposed`` with no slot yet held: confirm ``requested_slot_id`` -> confirmed.
    - Already ``confirmed`` on the *same* slot: no-op (the re-confirm the task calls out).
    - Already ``confirmed`` (or ``booked``) on a *different* slot: rejected as a conflict —
      a connection has exactly one confirmed slot; changing it is a reject-then-repropose,
      not a silent overwrite.

    Returns ``(new_state, held_slot_id, changed)``.
    """
    if cur_state == "proposed":
        return "confirmed", requested_slot_id, True
    if cur_state in ("confirmed", "booked"):
        if confirmed_slot_id == requested_slot_id:
            return cur_state, requested_slot_id, False  # idempotent re-confirm
        raise ValueError(
            f"connection already holds slot {confirmed_slot_id!r}; "
            f"cannot confirm a different slot {requested_slot_id!r}"
        )
    raise ValueError(f"cannot confirm from state {cur_state!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a booking state transition.")
    parser.add_argument("cur", choices=STATES, help="current state")
    parser.add_argument("nxt", choices=STATES, help="proposed next state")
    args = parser.parse_args(argv)

    ok = can_transition(args.cur, args.nxt)
    idempotent = args.cur == args.nxt
    print(
        f"{args.cur} -> {args.nxt}: "
        + ("allowed" if ok else "ILLEGAL")
        + (" (idempotent no-op)" if ok and idempotent else "")
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
