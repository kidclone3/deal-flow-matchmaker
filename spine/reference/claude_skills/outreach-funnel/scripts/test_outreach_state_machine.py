"""Tests for the outreach funnel state machine.

Runs under pytest (`python -m pytest -q`) or unittest
(`python -m unittest test_outreach_state_machine`). Plain assert-style so both
discover the same cases.
"""

from outreach_state_machine import (
    INITIAL_STATE,
    IllegalTransition,
    Transition,
    apply,
    can_transition,
    current_state,
    is_terminal,
    outreach_key,
)


# --- The happy path: drafted -> sent -> replied -> scheduled ----------------
def test_legal_full_path_to_scheduled():
    log = []  # empty log == drafted
    assert current_state(log) == INITIAL_STATE
    log = apply(log, Transition("drafted", "sent"))
    log = apply(log, Transition("sent", "replied"))
    log = apply(log, Transition("replied", "scheduled"))
    assert current_state(log) == "scheduled"
    assert is_terminal("scheduled")
    # every transition wrote an activity-event row
    assert [e.state for e in log] == ["sent", "replied", "scheduled"]


def test_declined_is_a_legal_terminal():
    log = apply([], Transition("drafted", "sent"))
    log = apply(log, Transition("sent", "declined"))
    assert current_state(log) == "declined"
    assert is_terminal("declined")


def test_no_reply_terminal_from_sent():
    log = apply([], Transition("drafted", "sent"))
    log = apply(log, Transition("sent", "no_reply"))
    assert is_terminal(current_state(log))


# --- Illegal jumps are rejected loudly --------------------------------------
def test_illegal_jump_drafted_to_scheduled_raises():
    try:
        apply([], Transition("drafted", "scheduled"))
    except IllegalTransition as exc:
        assert exc.current == "drafted"
        assert exc.attempted == "scheduled"
    else:
        raise AssertionError("expected IllegalTransition drafted -> scheduled")


def test_illegal_jump_uses_actual_current_not_stale_src():
    # Funnel is at `sent`; a caller passes a bogus src claiming `replied`.
    log = apply([], Transition("drafted", "sent"))
    # replied -> declined is a legal edge in the map, but the funnel is at
    # `sent`, and sent -> ... does allow declined, so pick a truly illegal dst.
    try:
        apply(log, Transition("replied", "scheduled"))  # sent -> scheduled is illegal
    except IllegalTransition as exc:
        assert exc.current == "sent"  # validated against reality, not the src
    else:
        raise AssertionError("expected rejection based on actual current state")


def test_can_transition_rejects_unknown_states():
    assert not can_transition("drafted", "bogus")
    assert not can_transition("bogus", "sent")
    assert can_transition("drafted", "sent")
    assert not can_transition("scheduled", "sent")  # terminal has no exits


# --- Idempotent re-apply of a terminal transition is a no-op ----------------
def test_idempotent_terminal_reapply_is_noop():
    log = apply([], Transition("drafted", "sent"))
    log = apply(log, Transition("sent", "replied"))
    log = apply(log, Transition("replied", "scheduled"))
    before = list(log)
    # A duplicate "meeting booked" callback arrives (webhook retry / pain #7):
    again = apply(log, Transition("replied", "scheduled"))
    assert again == before  # no error, no duplicate event row
    assert len(again) == len(before)


def test_idempotent_reapply_declined_is_noop():
    log = apply([], Transition("drafted", "sent"))
    log = apply(log, Transition("sent", "declined"))
    before = list(log)
    again = apply(log, Transition("sent", "declined"))
    assert again == before


def test_reapply_non_terminal_is_not_silently_swallowed():
    # Re-sending when already `sent` is not a legal self-loop and is not a
    # terminal no-op — it must raise so a bug can't masquerade as idempotency.
    log = apply([], Transition("drafted", "sent"))
    try:
        apply(log, Transition("drafted", "sent"))
    except IllegalTransition:
        pass
    else:
        raise AssertionError("re-sending from sent should not be a silent no-op")


# --- failed is recoverable (reaper + retry) ---------------------------------
def test_failed_can_resume_to_drafted():
    log = apply([], Transition("drafted", "sent"))
    log = apply(log, Transition("sent", "failed"))  # reaper flips stuck job
    assert not is_terminal("failed")
    log = apply(log, Transition("failed", "drafted"))  # retry affordance
    assert current_state(log) == "drafted"


def test_apply_does_not_mutate_input_log():
    log = apply([], Transition("drafted", "sent"))
    snapshot = list(log)
    _ = apply(log, Transition("sent", "replied"))
    assert log == snapshot  # original untouched — apply is pure


# --- outreach_key stability (the uniqueness gate) ---------------------------
def test_key_is_stable_for_same_inputs():
    assert outreach_key("s1", "p1") == outreach_key("s1", "p1")


def test_key_is_order_sensitive():
    # startup and partner are not interchangeable — swapping must differ.
    assert outreach_key("a", "b") != outreach_key("b", "a")


def test_key_distinguishes_partners():
    assert outreach_key("s1", "p1") != outreach_key("s1", "p2")


def test_key_format():
    assert outreach_key("s1", "p1") == "outreach:s1:p1"


if __name__ == "__main__":  # pragma: no cover
    import unittest

    # Allow `python test_outreach_state_machine.py` to run via unittest by
    # wrapping the module-level test functions.
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for name, obj in sorted(globals().items()):
        if name.startswith("test_") and callable(obj):
            suite.addTest(unittest.FunctionTestCase(obj))
    unittest.TextTestRunner(verbosity=2).run(suite)
