"""Tests for the post-interrupt workflow topology.

The original human-confirm interrupt nodes
(``_human_confirm_sketch_node``, ``_human_confirm_req_arch_node``,
``_human_confirm_final_node``) were removed when the workflow became
fully automatic. These tests now assert that:

1. ``extract_interrupt_payload`` still works (used by the CLI as a
   safety net for ad-hoc graphs).
2. The default compiled workflow no longer contains any
   ``human_confirm_*`` nodes.
3. A separately-built minimal interrupt graph still drives
   ``interrupt`` / ``Command(resume=...)`` correctly.
"""

from typing import TypedDict

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command, Interrupt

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
# Compiled workflow must no longer contain human_confirm nodes
# --------------------------------------------------------------------------- #


def test_graph_has_no_human_confirm_nodes():
    """Workflow is fully automatic; verify no human-confirm nodes remain."""
    from vibeforge.providers import router as _r

    def _mock_llm(cfg, provs):
        class FakeLLM:
            pass

        return FakeLLM()

    _r.create_llm = _mock_llm
    from vibeforge.config import load_config_cascade
    from vibeforge.engine.graph import create_workflow

    cfg = load_config_cascade(require_at_least_one=False)
    app = create_workflow(cfg.agents, cfg.providers)
    node_names = list(app.nodes)
    human_nodes = [n for n in node_names if n.startswith("human_confirm")]
    assert human_nodes == [], f"Unexpected human-confirm nodes: {human_nodes}"


# --------------------------------------------------------------------------- #
# Interrupt / resume still works on a minimal graph (CLI safety net)
# --------------------------------------------------------------------------- #


def _build_minimal_interrupt_graph():
    """Build a one-node graph that uses LangGraph's interrupt pattern."""
    from langgraph.types import interrupt

    class S(TypedDict):
        history: list  # type: ignore[type-arg]
        decision: str

    def node(state):
        decision = interrupt({"msg": "ok?"})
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
