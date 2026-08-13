"""LangGraph workflow definition and compilation."""

from typing import Dict, Any, Callable, Optional

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command, interrupt

from vibeforge.engine.state import AgentState
from vibeforge.engine.conditions import route_after_supervisor
from vibeforge.providers.models import AgentConfig, ProviderConfig
from vibeforge.providers.router import LLMRouter, create_llm

# Import agents
from vibeforge.agents.pm import PMAgent
from vibeforge.agents.architect import ArchitectAgent
from vibeforge.agents.frontend import FrontendAgent
from vibeforge.agents.tester import TesterAgent
from vibeforge.agents.supervisor import SupervisorAgent
from vibeforge.agents.drift_checker import DriftCheckerAgent
from vibeforge.agents.sketchpad import SketchpadAgent
from vibeforge.agents.memory import MemoryAgent


# --------------------------------------------------------------------------- #
# Special sentinel values used inside the resume payload to drive
# branching decisions in human-confirm nodes.
# --------------------------------------------------------------------------- #
CONFIRM_YES = "yes"
CONFIRM_ABORT = "abort"


def create_workflow(
    agent_configs: Dict[str, AgentConfig],
    providers: Dict[str, ProviderConfig],
    llm_router: Optional[LLMRouter] = None,
) -> Any:
    """
    Create and compile the LangGraph workflow.

    Args:
        agent_configs: Configuration for all agents
        providers: Configuration for all LLM providers
        llm_router: Optional shared ``LLMRouter`` instance. When provided,
            the same LLM instance is reused across agents that share a
            ``(provider, model)`` pair. BUG-021 fix: without this, every
            ``create_workflow`` call (and there is one per tool invocation
            in the MCP server) re-instantiates every LLM, which is wasteful
            for stateful providers (OpenAI, Anthropic) and outright breaks
            for providers that require a one-time handshake.

    Returns:
        Compiled LangGraph application
    """
    router = llm_router or LLMRouter(providers)
    agents_dict = _initialize_agents(agent_configs, providers, router=router)
    workflow = _build_workflow_graph(agents_dict)

    checkpointer = MemorySaver()
    app = workflow.compile(checkpointer=checkpointer)
    return app


def _initialize_agents(
    agent_configs: Dict[str, AgentConfig],
    providers: Dict[str, ProviderConfig],
    router: Optional[LLMRouter] = None,
) -> Dict[str, Any]:
    """Initialize all agent instances.

    BUG-021 fix: take an optional ``LLMRouter`` so the same LLM instance
    is reused when ``(provider, model)`` is identical across agents.
    """
    def get_llm(config: AgentConfig):
        return router.get_llm(config) if router is not None else create_llm(config, providers)

    def get_config(name: str, fallback: str = "pm") -> AgentConfig:
        if name in agent_configs:
            return agent_configs[name]
        if fallback in agent_configs:
            return agent_configs[fallback]
        if "pm" in agent_configs:
            return agent_configs["pm"]
        if agent_configs:
            return next(iter(agent_configs.values()))
        raise ValueError(f"No agent configs provided (need at least one)")

    agents = {
        "memory": MemoryAgent(
            get_config("memory", "pm"),
            get_llm(get_config("memory", "pm")),
            memory_dir=".vibeforge/memory",
        ),
        "sketchpad": SketchpadAgent(
            get_config("sketchpad", "pm"),
            get_llm(get_config("sketchpad", "pm")),
        ),
        "pm": PMAgent(
            get_config("pm"),
            get_llm(get_config("pm")),
        ),
        "supervisor": SupervisorAgent(
            get_config("supervisor"),
            get_llm(get_config("supervisor")),
        ),
        "drift": DriftCheckerAgent(
            get_config("drift_checker"),
            get_llm(get_config("drift_checker")),
        ),
        "architect": ArchitectAgent(
            get_config("architect"),
            get_llm(get_config("architect")),
        ),
        "frontend": FrontendAgent(
            get_config("frontend", "frontend_dev"),
            get_llm(get_config("frontend", "frontend_dev")),
        ),
        "tester": TesterAgent(
            get_config("tester", "test_dev"),
            get_llm(get_config("tester", "test_dev")),
        ),
    }

    return agents


def _wrap_agent(agent, method: str = "run") -> Callable[[AgentState], Command]:
    """Wrap an agent's method as a workflow node."""

    def node(state: AgentState) -> Command:
        agent_method = getattr(agent, method)
        return agent_method(state)

    return node


def _memory_init_node_factory(agents: Dict[str, Any]) -> Callable[[AgentState], Command]:
    def node(state: AgentState) -> Command:
        return agents["memory"].run(state)

    return node


def _build_workflow_graph(agents: Dict[str, Any]) -> StateGraph:
    """Build the complete workflow graph.

    Topology (high level):

        memory_init -> sketchpad -> human_confirm_sketch -> pm
        pm -> supervisor_pm -> drift_pm --(PASS)-> architect
                                         --(REJECT)-> pm (retry)
                                         --(HALT or max retries)-> human_confirm_final
        architect -> supervisor_arch -> drift_arch -> (PASS)-> human_confirm_req_arch
                                                   -> (REJECT)-> architect (retry)
        human_confirm_req_arch -> frontend -> tester -> supervisor_final -> drift_final
        drift_final --(PASS)-> final_package
                   --(REJECT frontend)-> frontend (retry)
                   --(REJECT test)-> tester (retry)
                   --(HALT or max retries)-> human_confirm_final
        final_package -> memory_final -> human_confirm_final -> END

    BUG-001/003 fix: route_after_supervisor now uses phase_retry_counts
    (per-phase) rather than the single shared retry_count, and the
    conditional edges list every reachable node so LangGraph never
    raises KeyError.
    """
    workflow = StateGraph(AgentState)

    # Bind agent methods to nodes
    memory_init = _memory_init_node_factory(agents)
    sketchpad_node = _wrap_agent(agents["sketchpad"])
    pm_node = _wrap_agent(agents["pm"])
    supervisor_node = _wrap_agent(agents["supervisor"])
    drift_node = _wrap_agent(agents["drift"])
    architect_node = _wrap_agent(agents["architect"])
    frontend_node = _wrap_agent(agents["frontend"])
    tester_node = _wrap_agent(agents["tester"])
    memory_save = _wrap_agent(agents["memory"], method="save_run")

    workflow.add_node("memory_init", memory_init)
    workflow.add_node("sketchpad", sketchpad_node)
    workflow.add_node("human_confirm_sketch", _human_confirm_sketch_node)
    workflow.add_node("pm", pm_node)
    workflow.add_node("supervisor_pm", supervisor_node)
    workflow.add_node("drift_pm", drift_node)
    workflow.add_node("architect", architect_node)
    workflow.add_node("supervisor_arch", _wrap_agent(agents["supervisor"]))
    workflow.add_node("drift_arch", _wrap_agent(agents["drift"]))
    workflow.add_node("human_confirm_req_arch", _human_confirm_req_arch_node)
    workflow.add_node("frontend", frontend_node)
    workflow.add_node("tester", tester_node)
    workflow.add_node("supervisor_final", _wrap_agent(agents["supervisor"]))
    workflow.add_node("drift_final", _wrap_agent(agents["drift"]))
    workflow.add_node("memory_final", memory_save)
    workflow.add_node("final_package", _final_package_node)
    workflow.add_node("human_confirm_final", _human_confirm_final_node)

    workflow.set_entry_point("memory_init")

    workflow.add_edge("memory_init", "sketchpad")
    workflow.add_edge("sketchpad", "human_confirm_sketch")
    workflow.add_edge("human_confirm_sketch", "pm")

    workflow.add_edge("pm", "supervisor_pm")
    workflow.add_edge("supervisor_pm", "drift_pm")
    workflow.add_conditional_edges(
        "drift_pm",
        route_after_supervisor,
        {
            "architect": "architect",
            "pm": "pm",
            "human_confirm_final": "human_confirm_final",
        },
    )

    workflow.add_edge("architect", "supervisor_arch")
    workflow.add_edge("supervisor_arch", "drift_arch")
    workflow.add_conditional_edges(
        "drift_arch",
        route_after_supervisor,
        {
            "human_confirm_req_arch": "human_confirm_req_arch",
            "architect": "architect",
            "human_confirm_final": "human_confirm_final",
        },
    )

    workflow.add_edge("human_confirm_req_arch", "frontend")
    workflow.add_edge("frontend", "tester")
    workflow.add_edge("tester", "supervisor_final")
    workflow.add_edge("supervisor_final", "drift_final")
    workflow.add_conditional_edges(
        "drift_final",
        route_after_supervisor,
        {
            "final_package": "final_package",
            "frontend": "frontend",
            "tester": "tester",
            "human_confirm_final": "human_confirm_final",
        },
    )

    workflow.add_edge("final_package", "memory_final")
    workflow.add_edge("memory_final", "human_confirm_final")
    workflow.add_edge("human_confirm_final", END)

    return workflow


# --------------------------------------------------------------------------- #
# Human-in-the-loop nodes
# --------------------------------------------------------------------------- #


def _ask_user(payload: Dict[str, Any]) -> str:
    """Call ``interrupt`` and return the user's response.

    BUG-005/018 fix: LangGraph's ``interrupt`` raises a ``GraphInterrupt``
    exception on the first call and returns the resume value on the
    second. The old code expected an event dict in the stream, which
    never arrived, so the CLI/MCP never resumed.
    """
    return interrupt(payload)


def _normalise_response(response: Any) -> str:
    """Normalise a resume payload into a single string decision.

    Accepts either a plain string (e.g. "yes", "abort", or feedback)
    or a dict like {"decision": "yes", "feedback": "..."}.
    """
    if response is None:
        return ""
    if isinstance(response, str):
        return response.strip()
    if isinstance(response, dict):
        decision = response.get("decision") or response.get("feedback") or ""
        if isinstance(decision, str):
            return decision.strip()
    return str(response).strip()


def _classify(response: Any) -> tuple[str, str]:
    """Classify a resume value into (decision_key, raw_text).

    Returns:
        decision_key: one of "yes", "abort", "feedback"
        raw_text: the user-supplied text with original casing preserved
    """
    raw = _normalise_response(response)
    lowered = raw.lower()
    if lowered == CONFIRM_ABORT:
        return CONFIRM_ABORT, raw
    if lowered in (CONFIRM_YES, ""):
        return CONFIRM_YES, raw
    return "feedback", raw


def _human_confirm_sketch_node(state: AgentState) -> Command:
    """Human confirmation of the sketchpad output.

    Decision semantics:
      * "yes"          -> continue to PM
      * "abort"        -> jump straight to human_confirm_final
      * anything else  -> treat as feedback, restart sketchpad with the
                          feedback injected into the prompt
    """
    sketch_content = state.get("sketch_content", "")
    core_intent = state.get("core_intent", "")

    response = _ask_user({
        "type": "human_confirm_sketch",
        "message": (
            f"Core Intent extracted:\n{core_intent}\n\nSketch:\n{sketch_content}\n\n"
            "Reply 'yes' to continue, 'abort' to stop, or provide feedback to refine."
        ),
        "state": {
            "sketch_content": sketch_content,
            "core_intent": core_intent,
        },
    })
    decision_key, raw = _classify(response)

    updates: Dict[str, Any] = {
        "user_decisions": list(state.get("user_decisions", [])) + [
            {"phase": "sketch", "decision": decision_key, "raw": raw}
        ],
    }

    if decision_key == CONFIRM_ABORT:
        updates["current_phase"] = "sketch_aborted"
        return Command(update=updates, goto="human_confirm_final")

    if decision_key == CONFIRM_YES:
        updates["current_phase"] = "sketch_confirmed"
        updates["human_feedback"] = ""
        return Command(update=updates, goto="pm")

    # Anything else is feedback -> loop back to sketchpad with feedback.
    updates["current_phase"] = "sketch_refining"
    updates["human_feedback"] = raw
    return Command(update=updates, goto="sketchpad")


def _human_confirm_req_arch_node(state: AgentState) -> Command:
    """Human confirmation of PRD + Tech Stack before implementation.

    Decision semantics match ``_human_confirm_sketch_node``.
    """
    prd = state.get("prd", "")
    tech_stack = state.get("tech_stack", "")

    response = _ask_user({
        "type": "human_confirm_req_arch",
        "message": (
            f"Please review the PRD and Technical Architecture:\n\n"
            f"--- PRD ---\n{prd[:2000]}...\n\n--- Tech Stack ---\n{tech_stack[:2000]}...\n\n"
            "Reply 'yes' to continue, 'abort' to stop, or provide feedback."
        ),
        "state": {
            "prd": prd,
            "tech_stack": tech_stack,
        },
    })
    decision_key, raw = _classify(response)

    updates: Dict[str, Any] = {
        "user_decisions": list(state.get("user_decisions", [])) + [
            {"phase": "req_arch", "decision": decision_key, "raw": raw}
        ],
    }

    if decision_key == CONFIRM_ABORT:
        updates["current_phase"] = "req_arch_aborted"
        return Command(update=updates, goto="human_confirm_final")

    if decision_key == CONFIRM_YES:
        updates["current_phase"] = "req_arch_confirmed"
        updates["human_feedback"] = ""
        return Command(update=updates, goto="frontend")

    # Treat as feedback -> go back to architect to regenerate the stack
    # using the feedback (and reset the arch retry counter so the user
    # is not penalised for their first feedback round).
    updates["current_phase"] = "req_arch_refining"
    updates["human_feedback"] = raw
    new_phase_retries = dict(state.get("phase_retry_counts") or {})
    new_phase_retries["arch"] = 0
    updates["phase_retry_counts"] = new_phase_retries
    return Command(update=updates, goto="architect")


def _human_confirm_final_node(state: AgentState) -> Command:
    """Final human confirmation.

    Decision semantics:
      * "yes"   -> terminate the workflow
      * "abort" -> terminate the workflow (same effect as 'yes' since
                   this is the last node, but recorded for clarity)
      * other   -> record the feedback and terminate (the caller can
                   re-run ``vibeforge run`` with the feedback injected
                   into the next query)
    """
    prd = state.get("prd", "")
    tech_stack = state.get("tech_stack", "")
    test_plan = state.get("test_plan", "")
    iteration_log = state.get("iteration_log", [])
    current_phase = state.get("current_phase", "")
    supervisor_signal = state.get("supervisor_signal", "")

    issues = []
    for entry in iteration_log[-5:]:
        if entry.get("action") in ("REJECT", "HALT"):
            issues.append(f"- [{entry['agent']}] {entry.get('reason', '')[:100]}")

    issues_text = "\n".join(issues) if issues else "No recent issues"

    response = _ask_user({
        "type": "human_confirm_final",
        "message": (
            f"Workflow paused at phase: {current_phase}\nSignal: {supervisor_signal}\n\n"
            f"Recent issues:\n{issues_text}\n\n"
            f"Documents:\n- PRD: {len(prd)} chars\n- Tech Stack: {len(tech_stack)} chars\n- Test Plan: {len(test_plan)} chars\n\n"
            "Reply 'yes' to finish, 'abort' to stop, or provide feedback to record."
        ),
        "state": {
            "prd": prd,
            "tech_stack": tech_stack,
            "test_plan": test_plan,
        },
    })
    decision_key, raw = _classify(response)

    updates: Dict[str, Any] = {
        "current_phase": "final_confirmed",
        "user_decisions": list(state.get("user_decisions", [])) + [
            {"phase": "final", "decision": decision_key, "raw": raw}
        ],
        "human_feedback": "" if decision_key in (CONFIRM_YES, CONFIRM_ABORT) else raw,
    }
    return Command(update=updates)


def _final_package_node(state: AgentState) -> Command:
    """Aggregate all artefacts into a single delivery package."""
    prd = state.get("prd", "")
    tech_stack = state.get("tech_stack", "")
    frontend_code = state.get("frontend_code", "")
    test_plan = state.get("test_plan", "")
    iteration_log = state.get("iteration_log", [])
    core_intent = state.get("core_intent", "")
    user_query = state.get("user_query", "")

    log_summary = [
        f"{i}. [{entry.get('timestamp', '')}] {entry.get('agent', '')}: {entry.get('action', '')}"
        for i, entry in enumerate(iteration_log, 1)
    ]
    log_text = "\n".join(log_summary) if log_summary else "No iterations recorded."

    final_package = f"""# VibeForge Delivery Package

## Project Overview
**Core Intent**: {core_intent}
**User Query**: {user_query}

---

## Product Requirements Document

{prd}

---

## Technical Stack & Architecture

{tech_stack}

---

## Frontend Implementation

{frontend_code}

---

## Test Plan

{test_plan}

---

## Iteration Log

{log_text}

---

*Generated by VibeForge Multi-Agent Framework*
"""
    return Command(update={
        "final_package": final_package,
        "current_phase": "final_package_done",
    })