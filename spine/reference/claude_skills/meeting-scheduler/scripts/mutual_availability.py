"""Pure mutual-availability engine for the Deal-flow Matchmaker scheduler.

The governing rule (pattern doc §4.3): the LLM drafts the *message*; deterministic
code owns the *slots*. Nothing here talks to an LLM or a calendar API. It takes two
sets of free/busy availability and computes, exactly and testably, when a startup and
a staff member can actually meet.

Everything operates in UTC. Callers must pass timezone-aware datetimes (convert at the
edge, compute in the middle) — a naive datetime is rejected rather than silently
compared against an aware one, because Python raises on mixed comparisons only *some*
of the time and a scheduler that books the wrong hour is worse than one that refuses.

An interval is a ``(start, end)`` tuple of tz-aware ``datetime`` with ``start < end``.
Availability is a list of such intervals. A proposed slot is itself an interval.

Importable (``intersect``, ``propose_slots``) and runnable as a CLI:

    python mutual_availability.py --help
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

Interval = tuple[datetime, datetime]


# --------------------------------------------------------------------------- #
# Validation helpers
# --------------------------------------------------------------------------- #
def _require_aware(dt: datetime, label: str) -> datetime:
    """Reject naive datetimes; normalise everything to UTC.

    Mixing naive and aware datetimes is the classic scheduling foot-gun — the
    comparison raises, or worse, an offset gets dropped and a 9am-Sydney slot is
    booked as 9am-UTC. We fail loud at the boundary instead.
    """
    if not isinstance(dt, datetime):
        raise TypeError(f"{label} must be a datetime, got {type(dt).__name__}")
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError(f"{label} must be timezone-aware (UTC). Convert at the edge.")
    return dt.astimezone(timezone.utc)


def _normalise(intervals: list[Interval], label: str) -> list[Interval]:
    """Validate, sort, and merge overlapping/adjacent intervals within one set.

    Merging *within* a set first means a caller's messy calendar export (two
    back-to-back free blocks, or accidental overlaps) can't inflate the slot count or
    produce duplicate proposals downstream.
    """
    cleaned: list[Interval] = []
    for raw in intervals:
        if len(raw) != 2:
            raise ValueError(f"{label} interval must be (start, end), got {raw!r}")
        start = _require_aware(raw[0], f"{label} start")
        end = _require_aware(raw[1], f"{label} end")
        if start >= end:
            raise ValueError(f"{label} interval start must be before end: {raw!r}")
        cleaned.append((start, end))

    cleaned.sort(key=lambda iv: iv[0])
    merged: list[Interval] = []
    for start, end in cleaned:
        if merged and start <= merged[-1][1]:
            # overlapping or touching — extend the previous block
            prev_start, prev_end = merged[-1]
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


# --------------------------------------------------------------------------- #
# Core engine
# --------------------------------------------------------------------------- #
def intersect(a_intervals: list[Interval], b_intervals: list[Interval]) -> list[Interval]:
    """Overlap of two availability sets: when are *both* parties free?

    Returns a sorted, non-overlapping list of intervals. Empty when there is no
    common time. This is a pure set operation — deterministic, order-independent in
    its inputs, and the single testable heart of the scheduler.
    """
    a = _normalise(a_intervals, "a")
    b = _normalise(b_intervals, "b")

    out: list[Interval] = []
    i = j = 0
    while i < len(a) and j < len(b):
        start = max(a[i][0], b[j][0])
        end = min(a[i][1], b[j][1])
        if start < end:
            out.append((start, end))
        # advance whichever interval ends first
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def propose_slots(
    intersection: list[Interval],
    duration_minutes: int,
    granularity_minutes: int = 30,
    max_slots: int = 3,
    min_lead_minutes: int = 0,
    now: datetime | None = None,
) -> list[Interval]:
    """Slice a mutual-availability overlap into concrete bookable slots.

    Within each overlap block, candidate slot starts step by ``granularity_minutes``
    (s, s+g, s+2g, …) and a slot is kept only if the full ``duration_minutes`` fits
    before the block ends. So a 60-minute meeting needs a 60-minute window — a 45-minute
    gap yields nothing rather than a truncated meeting.

    Lead-time filtering: pass ``now`` (tz-aware) to drop slots that start before
    ``now + min_lead_minutes`` — you can't propose a meeting for five minutes from now.
    When ``now`` is None the filter is skipped entirely (there is no reference point),
    which keeps tests deterministic; production callers should always pass ``now``.

    Returns at most ``max_slots`` slots in chronological order. The cap is applied
    last, across all blocks, so the earliest viable times win.
    """
    if duration_minutes <= 0:
        raise ValueError("duration_minutes must be positive")
    if granularity_minutes <= 0:
        raise ValueError("granularity_minutes must be positive")
    if max_slots < 0:
        raise ValueError("max_slots must be >= 0")

    duration = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=granularity_minutes)

    cutoff: datetime | None = None
    if now is not None:
        cutoff = _require_aware(now, "now") + timedelta(minutes=min_lead_minutes)

    # Re-normalise the overlap so callers can hand us a raw list too.
    blocks = _normalise(list(intersection), "intersection")

    slots: list[Interval] = []
    for block_start, block_end in blocks:
        slot_start = block_start
        while slot_start + duration <= block_end:
            slot_end = slot_start + duration
            if cutoff is None or slot_start >= cutoff:
                slots.append((slot_start, slot_end))
                if len(slots) >= max_slots:
                    return slots[:max_slots]
            slot_start += step
    return slots[:max_slots]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parse_intervals(spec: str) -> list[Interval]:
    """Parse a JSON list of [start_iso, end_iso] pairs into tz-aware intervals."""
    data = json.loads(spec)
    out: list[Interval] = []
    for pair in data:
        start = datetime.fromisoformat(pair[0])
        end = datetime.fromisoformat(pair[1])
        out.append((start, end))
    return out


def _iso(iv: Interval) -> list[str]:
    return [iv[0].isoformat(), iv[1].isoformat()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compute mutual availability and propose bookable meeting slots.",
        epilog='Example: --a \'[["2026-07-20T09:00:00+00:00","2026-07-20T12:00:00+00:00"]]\' '
        '--b \'[["2026-07-20T10:00:00+00:00","2026-07-20T11:30:00+00:00"]]\' --duration 30',
    )
    parser.add_argument("--a", required=True, help="JSON list of [start,end] ISO pairs (party A / startup)")
    parser.add_argument("--b", required=True, help="JSON list of [start,end] ISO pairs (party B / staff)")
    parser.add_argument("--duration", type=int, default=30, help="meeting duration in minutes")
    parser.add_argument("--granularity", type=int, default=30, help="candidate start step in minutes")
    parser.add_argument("--max-slots", type=int, default=3, help="maximum slots to propose")
    parser.add_argument("--min-lead", type=int, default=0, help="minimum lead time in minutes (needs --now)")
    parser.add_argument("--now", default=None, help="ISO datetime reference for lead filtering")
    args = parser.parse_args(argv)

    now = datetime.fromisoformat(args.now) if args.now else None
    overlap = intersect(_parse_intervals(args.a), _parse_intervals(args.b))
    slots = propose_slots(
        overlap,
        duration_minutes=args.duration,
        granularity_minutes=args.granularity,
        max_slots=args.max_slots,
        min_lead_minutes=args.min_lead,
        now=now,
    )
    print(json.dumps({"overlap": [_iso(iv) for iv in overlap], "slots": [_iso(iv) for iv in slots]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
