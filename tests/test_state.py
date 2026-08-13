"""Tests for VibeForge state module."""

import pytest
from datetime import datetime

from vibeforge.engine.state import AgentState, IterationEntry, AgentStateModel


class TestIterationEntry:
    """Tests for IterationEntry."""

    def test_create_iteration_entry(self):
        entry: IterationEntry = {
            "timestamp": datetime.now().isoformat(),
            "agent": "pm",
            "action": "PASS",
            "target_doc": "prd",
            "reason": "All checks passed",
            "resolution": "",
        }
        assert entry["agent"] == "pm"
        assert entry["action"] == "PASS"
        assert entry["target_doc"] == "prd"

    def test_create_warn_entry(self):
        # BUG-008 introduced "WARN" action type for memory save failures.
        entry: IterationEntry = {
            "timestamp": datetime.now().isoformat(),
            "agent": "memory",
            "action": "WARN",
            "target_doc": "memory",
            "reason": "Save failed",
            "resolution": "Continuing without persisting memory.",
        }
        assert entry["action"] == "WARN"


class TestAgentState:
    """Tests for AgentState TypedDict (must include new fields)."""

    def test_minimal_state_has_all_required_fields(self):
        """A well-formed state must include frontend_code, phase_retry_counts
        and the new rejection_feedback index (BUG-013)."""
        state: AgentState = {
            "prd": "",
            "tech_stack": "",
            "frontend_code": "",
            "test_plan": "",
            "iteration_log": [],
            "current_phase": "init",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "rejection_feedback": {},
            "user_decisions": [],
            "core_intent": "",
            "user_query": "Build a calculator app",
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        assert state["current_phase"] == "init"
        assert state["user_query"] == "Build a calculator app"
        assert state["phase_retry_counts"] == {}
        assert state["rejection_feedback"] == {}
        assert state["frontend_code"] == ""

    def test_state_with_documents(self):
        state: AgentState = {
            "prd": "# PRD content",
            "tech_stack": "# Tech stack content",
            "frontend_code": "# Frontend code",
            "test_plan": "# Test plan content",
            "iteration_log": [],
            "current_phase": "pm_done",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "rejection_feedback": {},
            "user_decisions": [],
            "core_intent": "A simple calculator",
            "user_query": "Build a calculator app",
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        assert state["prd"] == "# PRD content"
        assert state["frontend_code"] == "# Frontend code"
        assert len(state["iteration_log"]) == 0


class TestAgentStateModel:
    """Tests for AgentStateModel Pydantic model."""

    def test_model_creation(self):
        model = AgentStateModel(
            user_query="Test query",
            current_phase="init",
        )
        assert model.user_query == "Test query"
        assert model.current_phase == "init"
        assert model.phase_retry_counts == {}
        assert model.rejection_feedback == {}
        assert model.frontend_code == ""

    def test_to_typed_dict(self):
        model = AgentStateModel(
            user_query="Test",
            current_phase="pm_done",
            frontend_code="// frontend",
            rejection_feedback={"prd": [{"reason": "Add AC for X"}]},
        )
        state = model.to_typed_dict()
        assert isinstance(state, dict)
        assert state["user_query"] == "Test"
        assert state["current_phase"] == "pm_done"
        assert state["frontend_code"] == "// frontend"
        assert state["rejection_feedback"] == {"prd": [{"reason": "Add AC for X"}]}

    def test_from_typed_dict(self):
        state: AgentState = {
            "prd": "# PRD",
            "tech_stack": "# Tech",
            "frontend_code": "# FE",
            "test_plan": "",
            "iteration_log": [],
            "current_phase": "init",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {"pm": 2},
            "rejection_feedback": {"prd": [{"reason": "missing AC"}]},
            "user_decisions": [],
            "core_intent": "",
            "user_query": "Test",
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        model = AgentStateModel.from_typed_dict(state)
        assert model.prd == "# PRD"
        assert model.user_query == "Test"
        assert model.phase_retry_counts == {"pm": 2}
        assert model.rejection_feedback == {"prd": [{"reason": "missing AC"}]}
        assert model.frontend_code == "# FE"
