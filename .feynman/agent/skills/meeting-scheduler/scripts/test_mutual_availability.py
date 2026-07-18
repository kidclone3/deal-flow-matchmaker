"""Tests for the pure availability engine and the booking state machine.

Primary runner is pytest (``python -m pytest -q``). The __main__ block at the bottom
also executes every test directly (``python test_mutual_availability.py``) for a quick
smoke run; it still imports pytest for the ``pytest.raises`` assertions.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from booking import apply_transition, can_transition, confirm_slot
from mutual_availability import intersect, propose_slots

UTC = timezone.utc


def dt(hour: int, minute: int = 0, day: int = 20) -> datetime:
    return datetime(2026, 7, day, hour, minute, tzinfo=UTC)


# --------------------------------------------------------------------------- #
# intersect
# --------------------------------------------------------------------------- #
def test_intersect_no_overlap_is_empty():
    a = [(dt(9), dt(10))]
    b = [(dt(11), dt(12))]
    assert intersect(a, b) == []


def test_intersect_partial_overlap():
    a = [(dt(9), dt(12))]
    b = [(dt(10), dt(11, 30))]
    assert intersect(a, b) == [(dt(10), dt(11, 30))]


def test_intersect_multiple_blocks():
    a = [(dt(9), dt(11)), (dt(13), dt(15))]
    b = [(dt(10), dt(14))]
    assert intersect(a, b) == [(dt(10), dt(11)), (dt(13), dt(14))]


def test_intersect_merges_messy_input_within_a_set():
    # two touching/overlapping blocks in A collapse to one before intersecting
    a = [(dt(9), dt(10, 30)), (dt(10, 30), dt(12))]
    b = [(dt(9, 30), dt(11))]
    assert intersect(a, b) == [(dt(9, 30), dt(11))]


def test_intersect_is_symmetric():
    a = [(dt(9), dt(12))]
    b = [(dt(10), dt(11))]
    assert intersect(a, b) == intersect(b, a)


def test_intersect_rejects_naive_datetime():
    naive = datetime(2026, 7, 20, 9, 0)  # no tzinfo
    with pytest.raises(ValueError):
        intersect([(naive, datetime(2026, 7, 20, 10, 0))], [])


def test_intersect_rejects_inverted_interval():
    with pytest.raises(ValueError):
        intersect([(dt(10), dt(9))], [])


def test_intersect_converts_non_utc_to_utc():
    # +10:00 (Sydney-ish) 19:00 == 09:00 UTC; overlaps a 09:00-10:00 UTC block
    syd = timezone(timedelta(hours=10))
    a = [(datetime(2026, 7, 20, 19, 0, tzinfo=syd), datetime(2026, 7, 20, 20, 0, tzinfo=syd))]
    b = [(dt(9), dt(10))]
    assert intersect(a, b) == [(dt(9), dt(10))]


# --------------------------------------------------------------------------- #
# propose_slots
# --------------------------------------------------------------------------- #
def test_propose_no_overlap_no_slots():
    assert propose_slots([], duration_minutes=30) == []


def test_propose_partial_overlap_slices():
    overlap = [(dt(10), dt(11, 30))]
    slots = propose_slots(overlap, duration_minutes=30, granularity_minutes=30)
    assert slots == [(dt(10), dt(10, 30)), (dt(10, 30), dt(11)), (dt(11), dt(11, 30))]


def test_propose_duration_longer_than_window_yields_none():
    overlap = [(dt(10), dt(10, 45))]  # 45 min window
    assert propose_slots(overlap, duration_minutes=60) == []


def test_propose_duration_exactly_fills_window():
    overlap = [(dt(10), dt(11))]
    assert propose_slots(overlap, duration_minutes=60) == [(dt(10), dt(11))]


def test_propose_min_lead_filtering():
    overlap = [(dt(10), dt(12))]
    now = dt(9)  # +90 min lead => cutoff 10:30, so 10:00 slot is dropped
    slots = propose_slots(
        overlap, duration_minutes=30, granularity_minutes=30, min_lead_minutes=90, now=now
    )
    assert slots[0][0] == dt(10, 30)
    assert all(s[0] >= dt(10, 30) for s in slots)


def test_propose_min_lead_ignored_when_now_is_none():
    overlap = [(dt(10), dt(11))]
    slots = propose_slots(overlap, duration_minutes=30, min_lead_minutes=600, now=None)
    assert slots[0][0] == dt(10)  # no reference point => no filtering


def test_propose_max_slots_cap():
    overlap = [(dt(9), dt(17))]  # room for many 30-min slots
    slots = propose_slots(overlap, duration_minutes=30, granularity_minutes=30, max_slots=3)
    assert len(slots) == 3
    assert slots == [(dt(9), dt(9, 30)), (dt(9, 30), dt(10)), (dt(10), dt(10, 30))]


def test_propose_cap_spans_multiple_blocks_chronologically():
    overlap = [(dt(9), dt(9, 30)), (dt(13), dt(14, 30))]
    slots = propose_slots(overlap, duration_minutes=30, granularity_minutes=30, max_slots=3)
    assert slots == [(dt(9), dt(9, 30)), (dt(13), dt(13, 30)), (dt(13, 30), dt(14))]


def test_propose_granularity_larger_than_duration():
    overlap = [(dt(10), dt(12))]
    slots = propose_slots(overlap, duration_minutes=30, granularity_minutes=60)
    assert slots == [(dt(10), dt(10, 30)), (dt(11), dt(11, 30))]


def test_propose_rejects_bad_params():
    overlap = [(dt(10), dt(11))]
    with pytest.raises(ValueError):
        propose_slots(overlap, duration_minutes=0)
    with pytest.raises(ValueError):
        propose_slots(overlap, duration_minutes=30, granularity_minutes=0)


# --------------------------------------------------------------------------- #
# booking state machine
# --------------------------------------------------------------------------- #
def test_valid_forward_transitions():
    assert can_transition("proposed", "confirmed")
    assert can_transition("confirmed", "booked")
    assert can_transition("proposed", "rejected")
    assert can_transition("proposed", "expired")
    assert can_transition("confirmed", "expired")


def test_illegal_transitions_blocked():
    assert not can_transition("proposed", "booked")  # must confirm first
    assert not can_transition("booked", "confirmed")  # terminal
    assert not can_transition("rejected", "confirmed")
    assert not can_transition("expired", "booked")


def test_idempotent_self_transitions_allowed():
    for s in ("proposed", "confirmed", "booked", "rejected", "expired"):
        assert can_transition(s, s)


def test_apply_transition_reports_changed_flag():
    state, changed = apply_transition("proposed", "confirmed")
    assert state == "confirmed" and changed is True
    # idempotent replay: no change, safe to skip side effects
    state, changed = apply_transition("booked", "booked")
    assert state == "booked" and changed is False


def test_apply_transition_raises_on_illegal():
    with pytest.raises(ValueError):
        apply_transition("proposed", "booked")


def test_unknown_state_raises():
    with pytest.raises(ValueError):
        can_transition("proposed", "cancelled")


def test_confirm_slot_first_time():
    state, held, changed = confirm_slot("proposed", None, "slot-A")
    assert state == "confirmed" and held == "slot-A" and changed is True


def test_confirm_same_slot_is_idempotent_no_op():
    state, held, changed = confirm_slot("confirmed", "slot-A", "slot-A")
    assert state == "confirmed" and held == "slot-A" and changed is False
    # replaying against an already-booked connection on the same slot is also a no-op
    state, held, changed = confirm_slot("booked", "slot-A", "slot-A")
    assert state == "booked" and changed is False


def test_confirm_different_slot_is_conflict():
    with pytest.raises(ValueError):
        confirm_slot("confirmed", "slot-A", "slot-B")  # one confirmed booking per connection


# --------------------------------------------------------------------------- #
# Standalone runner (no pytest required)
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import traceback

    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    passed = failed = 0
    for fn in fns:
        try:
            fn()
            passed += 1
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)
