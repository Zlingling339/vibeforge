"""Tests for interrupt / resume behaviour introduced in phase 2.

These exercise the human-in-the-loop nodes in ``engine.graph`` and
their integration with LangGraph's ``interrupt`` / ``Command(resume=)``
flow.
"""

from typing import TypedDict

import pytest
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command, Interrupt

from vibeforge.engine.graph import (
    _human_confirm_sketch_node,
    _human_confirm_req_arch_node,
    _human_confirm_final_node,
)
from vibeforge.adapters._interrupt import extract_interrupt_payload
from vibeforge.engine.state import AgentState


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _state(**overrides) -> AgentState:
    base: AgentState = {
        "prd": "PRD",
        "tech_stack": "TECH",
        "frontend_code": "FE",
        "test_plan": "TEST",
        "iteration_log": [],
        "current_phase": "sketch_done",
        "supervisor_signal": "PASS",
        "retry_count": 0,
        "phase_retry_counts": {},
        "user_decisions": [],
        "core_intent": "intent",
        "user_query": "query",
        "human_feedback": "",
        "final_package": "",
        "sketch_content": "sketch",
    }
    base.update(overrides)  # type: ignore[arg-type]
    return base


# --------------------------------------------------------------------------- #
# Interrupt extraction helpers (BUG-018)
# --------------------------------------------------------------------------- #


class TestExtractInterruptPayload:
    def test_extracts_from_typed_interrupt(self):
        intr = Interrupt(value={"type": "x", "message": "m"}, id="abc")
        payload = extract_interrupt_payload({"__interrupt__": (intr,)})
        assert payload == {"type": "x", "message": "m"}

    def test_extracts_from_dict(self):
        payload = extract_interrupt_payload({"__interrupt__": {"type": "y", "message": "m"}})
        assert payload is not None
        assert payload["type"] == "y"

    def test_returns_none_for_non_interrupt_event(self):
        assert extract_interrupt_payload({"some_node": {"foo": "bar"}}) is None

    def test_returns_none_for_non_dict_event(self):
        assert extract_interrupt_payload("not a dict") is None
        assert extract_interrupt_payload(None) is None

    def test_extracts_from_tuple_with_multiple(self):
        intr_a = Interrupt(value={"a": 1}, id="1")
        intr_b = Interrupt(value={"b": 2}, id="2")
        payload = extract_interrupt_payload({"__interrupt__": (intr_a, intr_b)})
        # First valid Interrupt wins.
        assert payload == {"a": 1}

    def test_extracts_from_list(self):
        intr = Interrupt(value={"x": 1}, id="z")
        payload = extract_interrupt_payload({"__interrupt__": [intr]})
        assert payload == {"x": 1}

    def test_empty_interrupts_returns_none(self):
        assert extract_interrupt_payload({"__interrupt__": ()}) is None


# --------------------------------------------------------------------------- #
# Human-confirm node behaviour
#
# We patch ``interrupt`` inside ``vibeforge.engine.graph`` since the
# function is referenced as a module attribute.
# --------------------------------------------------------------------------- #


class TestHumanConfirmSketch:
    def test_yes_decision_routes_to_pm(self, monkeypatch):
        monkeypatch.setattr("vibeforge.engine.graph.interrupt", lambda payload: "yes")
        result = _human_confirm_sketch_node(_state())
        assert result.goto == "pm"
        assert result.update["current_phase"] == "sketch_confirmed"  # type: ignore[index]
        assert result.update["human_feedback"] == ""  # type: ignore[index]

    def test_abort_decision_routes_to_human_confirm_final(self, monkeypatch):
        monkeypatch.setattr("vibeforge.engine.graph.interrupt", lambda payload: "abort")
        result = _human_confirm_sketch_node(_state())
        assert result.goto == "human_confirm_final"
        assert result.update["current_phase"] == "sketch_aborted"  # type: ignore[index]

    def test_feedback_loops_back_to_sketchpad(self, monkeypatch):
        monkeypatch.setattr(
            "vibeforge.engine.graph.interrupt",
            lambda payload: "Please add auth support",
        )
        result = _human_confirm_sketch_node(_state())
        assert result.goto == "sketchpad"
        assert result.update["human_feedback"] == "Please add auth support"  # type: ignore[index]
        assert result.update["current_phase"] == "sketch_refining"  # type: ignore[index]

    def test_dict_payload_decision(self, monkeypatch):
        monkeypatch.setattr(
            "vibeforge.engine.graph.interrupt",
            lambda payload: {"decision": "yes"},
        )
        result = _human_confirm_sketch_node(_state())
        assert result.goto == "pm"


class TestHumanConfirmReqArch:
    def test_yes_routes_to_frontend(self, monkeypatch):
        monkeypatch.setattr("vibeforge.engine.graph.interrupt", lambda p: "yes")
        result = _human_confirm_req_arch_node(_state())
        assert result.goto == "frontend"

    def test_abort_routes_to_human_confirm_final(self, monkeypatch):
        monkeypatch.setattr("vibeforge.engine.graph.interrupt", lambda p: "abort")
        result = _human_confirm_req_arch_node(_state())
        assert result.goto == "human_confirm_final"

    def test_feedback_resets_arch_retry_counter(self, monkeypatch):
        monkeypatch.setattr(
            "vibeforge.engine.graph.interrupt",
            lambda p: "Use PostgreSQL instead",
        )
        state = _state(phase_retry_counts={"arch": 3})
        result = _human_confirm_req_arch_node(state)
        assert result.goto == "architect"
        assert result.update["phase_retry_counts"]["arch"] == 0  # type: ignore[index]
        assert result.update["human_feedback"] == "Use PostgreSQL instead"  # type: ignore[index]


class TestHumanConfirmFinal:
    def test_yes_terminates(self, monkeypatch):
        monkeypatch.setattr("vibeforge.engine.graph.interrupt", lambda p: "yes")
        result = _human_confirm_final_node(_state())
        # No goto -> terminal. Command defaults to () for goto.
        assert not result.goto or result.goto == ()
        assert result.update["current_phase"] == "final_confirmed"  # type: ignore[index]

    def test_abort_terminates_with_decision_recorded(self, monkeypatch):
        monkeypatch.setattr("vibeforge.engine.graph.interrupt", lambda p: "abort")
        result = _human_confirm_final_node(_state())
        decisions = result.update["user_decisions"]  # type: ignore[index]
        assert any(d.get("decision") == "abort" for d in decisions)

    def test_feedback_is_persisted_for_next_run(self, monkeypatch):
        monkeypatch.setattr(
            "vibeforge.engine.graph.interrupt",
            lambda p: "Please emphasise security",
        )
        result = _human_confirm_final_node(_state())
        assert result.update["human_feedback"] == "Please emphasise security"  # type: ignore[index]
        decisions = result.update["user_decisions"]  # type: ignore[index]
        assert any(d.get("decision") == "feedback" for d in decisions)


# --------------------------------------------------------------------------- #
# Full LangGraph integration test: an interrupt then resume cycle
# --------------------------------------------------------------------------- #


def _build_minimal_interrupt_graph():
    """Build a one-node graph that uses our interrupt pattern."""
    from vibeforge.engine.graph import _ask_user

    class S(TypedDict):
        history: list  # type: ignore[type-arg]
        decision: str

    def node(state):
        decision = _ask_user({"msg": "ok?"})
        return Command(update={"history": state["history"] + [decision], "decision": str(decision)})

    g = StateGraph(S)
    g.add_node("ask", node)
    g.set_entry_point("ask")
    g.add_edge("ask", END)
    return g.compile(checkpointer=MemorySaver())


def test_interrupt_resume_cycle():
    app = _build_minimal_interrupt_graph()
    cfg = {"configurable": {"thread_id": "t1"}}

    # First pass: should yield __interrupt__
    events = list(app.stream({"history": [], "decision": ""}, config=cfg))
    assert any("__interrupt__" in e for e in events)

    # Resume with "yes"
    events = list(app.stream(Command(resume="yes"), config=cfg))
    state = app.get_state(cfg)
    assert state.values["history"] == ["yes"]
    assert state.values["decision"] == "yes"


def test_interrupt_resume_with_dict_payload():
    app = _build_minimal_interrupt_graph()
    cfg = {"configurable": {"thread_id": "t2"}}

    list(app.stream({"history": [], "decision": ""}, config=cfg))
    list(app.stream(Command(resume={"decision": "no", "feedback": "x"}), config=cfg))
    state = app.get_state(cfg)
    assert state.values["history"] == [{"decision": "no", "feedback": "x"}]