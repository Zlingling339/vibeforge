"""Tests for VibeForge conditions module.

Aligned with the BUG-001/014 fix: routing reads from
``phase_retry_counts`` (per-phase), not the shared ``retry_count``.
"""

import pytest

from vibeforge.engine.state import AgentState
from vibeforge.engine.conditions import (
    route_after_supervisor,
    should_continue,
    _phase_key,
)


def _state(**overrides) -> AgentState:
    """Helper to build a minimal state with sensible defaults."""
    base: AgentState = {
        "prd": "",
        "tech_stack": "",
        "frontend_code": "",
        "test_plan": "",
        "iteration_log": [],
        "current_phase": "pm_done",
        "supervisor_signal": "PASS",
        "retry_count": 0,
        "phase_retry_counts": {},
        "user_decisions": [],
        "core_intent": "",
        "user_query": "",
        "human_feedback": "",
        "final_package": "",
        "sketch_content": "",
    }
    base.update(overrides)  # type: ignore[arg-type]
    return base


class TestRouteAfterSupervisor:
    """Tests for supervisor routing logic."""

    def test_pass_after_pm_routes_to_architect(self):
        state = _state(current_phase="pm_done", supervisor_signal="PASS")
        assert route_after_supervisor(state) == "architect"

    def test_pass_after_arch_routes_to_human_confirm(self):
        state = _state(current_phase="arch_done", supervisor_signal="PASS")
        assert route_after_supervisor(state) == "human_confirm_req_arch"

    def test_pass_after_frontend_routes_to_tester(self):
        state = _state(current_phase="frontend_done", supervisor_signal="PASS")
        assert route_after_supervisor(state) == "tester"

    def test_pass_after_test_routes_to_final_package(self):
        state = _state(current_phase="test_done", supervisor_signal="PASS")
        assert route_after_supervisor(state) == "final_package"

    def test_reject_with_retries_remaining_routes_to_owner(self):
        state = _state(
            current_phase="pm_done",
            supervisor_signal="REJECT",
            phase_retry_counts={"pm": 0},
        )
        assert route_after_supervisor(state) == "pm"

    def test_reject_at_max_retries_escalates(self):
        # Default max_retries is 3, so 3 means "already at limit -> escalate".
        state = _state(
            current_phase="pm_done",
            supervisor_signal="REJECT",
            phase_retry_counts={"pm": 3},
        )
        assert route_after_supervisor(state) == "human_confirm_final"

    def test_reject_for_frontend_routes_back_to_frontend(self):
        state = _state(
            current_phase="frontend_done",
            supervisor_signal="REJECT",
            phase_retry_counts={"frontend": 1},
        )
        assert route_after_supervisor(state) == "frontend"

    def test_halt_always_escalates_to_human(self):
        state = _state(current_phase="arch_done", supervisor_signal="HALT")
        assert route_after_supervisor(state) == "human_confirm_final"

    def test_retry_counter_is_per_phase_not_global(self):
        """BUG-014 regression test: pm retries should not affect arch counter."""
        state = _state(
            current_phase="arch_done",
            supervisor_signal="REJECT",
            phase_retry_counts={"pm": 99, "arch": 1},
        )
        # arch phase has only 1 retry, so it routes back to architect.
        assert route_after_supervisor(state) == "architect"

    def test_missing_phase_retry_counts_defaults_to_zero(self):
        """If phase_retry_counts is missing, treat as 0 retries used."""
        state = _state(
            current_phase="pm_done",
            supervisor_signal="REJECT",
            phase_retry_counts={},
        )
        assert route_after_supervisor(state) == "pm"

    def test_supervision_suffix_does_not_break_phase_matching(self):
        """``pm_done_supervised`` should still resolve to phase=pm."""
        state = _state(current_phase="pm_done_supervised", supervisor_signal="PASS")
        assert route_after_supervisor(state) == "architect"


class TestShouldContinue:
    def test_stops_on_halt(self):
        state = _state(supervisor_signal="HALT")
        assert should_continue(state) is False

    def test_stops_at_final_confirmed(self):
        state = _state(current_phase="final_confirmed")
        assert should_continue(state) is False

    def test_stops_at_final_package_done(self):
        state = _state(current_phase="final_package_done")
        assert should_continue(state) is False

    def test_continues_on_pass(self):
        state = _state(supervisor_signal="PASS", current_phase="pm_done")
        assert should_continue(state) is True


class TestPhaseKey:
    def test_extracts_pm(self):
        assert _phase_key("pm_done") == "pm"

    def test_extracts_arch(self):
        assert _phase_key("arch_done_supervised") == "arch"

    def test_extracts_frontend(self):
        assert _phase_key("frontend_done") == "frontend"

    def test_extracts_test(self):
        assert _phase_key("test_done") == "test"

    def test_empty_returns_init(self):
        assert _phase_key("") == "init"

    def test_unknown_returns_lowered(self):
        assert _phase_key("SomethingElse") == "somethingelse"
