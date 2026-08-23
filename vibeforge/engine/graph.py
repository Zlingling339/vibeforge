"""LangGraph workflow definition and compilation."""

import os
from pathlib import Path
from typing import Dict, Any, Callable, Optional

from langgraph.graph import StateGraph, END
from langgraph.types import Command

from vibeforge.engine.state import AgentState
from vibeforge.engine.conditions import route_after_supervisor
from vibeforge.engine.checkpointer import make_sqlite_saver, make_memory_saver
from vibeforge.providers.models import AgentConfig, ProviderConfig
from vibeforge.providers.router import LLMRouter, create_llm

# Import agents
from vibeforge.agents.pm import PMAgent
from vibeforge.agents.frontend import FrontendAgent
from vibeforge.agents.tester import TesterAgent
from vibeforge.agents.supervisor import SupervisorAgent
from vibeforge.agents.drift_checker import DriftCheckerAgent
from vibeforge.agents.memory import MemoryAgent


def create_workflow(
    agent_configs: Dict[str, AgentConfig],
    providers: Dict[str, ProviderConfig],
    llm_router: Optional[LLMRouter] = None,
    checkpointer: Optional[Any] = None,
    checkpoint_db_path: Optional[str | Path] = None,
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
        checkpointer: Optional pre-built checkpointer. If omitted we use
            ``SqliteSaver`` (Task 8) at ``checkpoint_db_path`` (or
            ``.vibeforge/checkpoints.sqlite`` by default). Set the
            environment variable ``VIBEFORGE_INMEMORY=1`` to force the
            old ``MemorySaver`` (useful for unit tests).

    Returns:
        Compiled LangGraph application. Note: callers that use a
        ``SqliteSaver`` (the default) MUST enter its context manager
        before invoking ``app.stream`` / ``app.get_state``.
    """
    router = llm_router or LLMRouter(providers)
    agents_dict = _initialize_agents(agent_configs, providers, router=router)
    workflow = _build_workflow_graph(agents_dict)

    if checkpointer is None:
        if os.environ.get("VIBEFORGE_INMEMORY") == "1":
            checkpointer = make_memory_saver()
        else:
            checkpointer = make_sqlite_saver(checkpoint_db_path)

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

    Fallback chain: when an agent's ``AgentConfig.fallback`` is non-empty,
    we materialise each fallback as a separate LLM via the router and
    pass them into the agent so ``_invoke_llm`` will try them in order
    after the primary LLM is exhausted.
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

    def fallback_llms_for(config: AgentConfig):
        return [get_llm(fb) for fb in (config.fallback or [])]

    agents = {
        "memory": MemoryAgent(
            get_config("memory", "pm"),
            get_llm(get_config("memory", "pm")),
            memory_dir=".vibeforge/memory",
            fallback_llms=fallback_llms_for(get_config("memory", "pm")),
        ),
        "pm": PMAgent(
            get_config("pm"),
            get_llm(get_config("pm")),
            fallback_llms=fallback_llms_for(get_config("pm")),
        ),
        "supervisor": SupervisorAgent(
            get_config("supervisor"),
            get_llm(get_config("supervisor")),
            fallback_llms=fallback_llms_for(get_config("supervisor")),
        ),
        "drift": DriftCheckerAgent(
            get_config("drift_checker"),
            get_llm(get_config("drift_checker")),
            fallback_llms=fallback_llms_for(get_config("drift_checker")),
        ),
        "frontend": FrontendAgent(
            get_config("frontend", "frontend_dev"),
            get_llm(get_config("frontend", "frontend_dev")),
            fallback_llms=fallback_llms_for(get_config("frontend", "frontend_dev")),
        ),
        "tester": TesterAgent(
            get_config("tester", "test_dev"),
            get_llm(get_config("tester", "test_dev")),
            fallback_llms=fallback_llms_for(get_config("tester", "test_dev")),
        ),
    }

    return agents


def _wrap_agent(agent, method: str = "run") -> Callable[[AgentState], Command]:
    """Wrap an agent's method as a workflow node.

    Resilience: if the agent raises ``LLMUnavailable``, we synthesise a
    Command that jumps straight to ``memory_final`` with a HALT signal
    instead of letting the workflow crash. The original exception is
    recorded in iteration_log for the user.
    """

    def node(state: AgentState) -> Command:
        from datetime import datetime
        from vibeforge.agents.resilient import is_llm_unavailable, LLMUnavailable
        import logging

        try:
            agent_method = getattr(agent, method)
            return agent_method(state)
        except LLMUnavailable as exc:
            log = logging.getLogger("vibeforge.graph")
            log.error("agent %s failed: %s", getattr(agent, "name", method), exc)
            iteration_log = list(state.get("iteration_log") or [])
            iteration_log.append({
                "timestamp": datetime.now().isoformat(),
                "agent": getattr(agent, "name", method),
                "action": "HALT",
                "target_doc": "",
                "reason": f"LLM unavailable: {exc}".split("from ")[0][:300],
                "resolution": "user input required",
            })
            return Command(
                update={
                    "supervisor_signal": "HALT",
                    "iteration_log": iteration_log,
                    "current_phase": "llm_unavailable",
                },
                goto="memory_final",
            )
        except Exception as exc:
            # Unknown exception — record and continue without crashing.
            log = logging.getLogger("vibeforge.graph")
            log.exception("agent %s raised unexpectedly", getattr(agent, "name", method))
            iteration_log = list(state.get("iteration_log") or [])
            iteration_log.append({
                "timestamp": datetime.now().isoformat(),
                "agent": getattr(agent, "name", method),
                "action": "ERROR",
                "target_doc": "",
                "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
                "resolution": "skipped",
            })
            return Command(
                update={
                    "iteration_log": iteration_log,
                    "current_phase": f"{state.get('current_phase', 'init')}_error",
                },
                goto="memory_final",
            )

    return node


def _memory_init_node_factory(agents: Dict[str, Any]) -> Callable[[AgentState], Command]:
    def node(state: AgentState) -> Command:
        return agents["memory"].run(state)

    return node


def _build_workflow_graph(agents: Dict[str, Any]) -> StateGraph:
    """Build the complete workflow graph (v3 trimmed).

    Topology:

        memory_init -> pm -> supervisor_pm -> frontend
        frontend -> supervisor_frontend -> drift_frontend -> tester
        tester -> supervisor_test
        supervisor_test --(PASS)--> final_package
                       --(REJECT)--> frontend (tester rejection feedback)
                       --(HALT/max)--> memory_final
        final_package -> memory_final -> END

    drift_frontend carries target_owner so REJECT can route to pm,
    frontend, or both (pm first then frontend). Tester is the
    adversarial reviewer that drives the closed-loop quality gate.

    BUG-028: sketchpad / architect / drift_pm removed. PM emits both
    PRD and a short TechStack subsection.
    """
    workflow = StateGraph(AgentState)

    # Bind agent methods to nodes
    memory_init = _memory_init_node_factory(agents)
    pm_node = _wrap_agent(agents["pm"])
    supervisor_node = _wrap_agent(agents["supervisor"])
    drift_node = _wrap_agent(agents["drift"])
    frontend_node = _wrap_agent(agents["frontend"])
    tester_node = _wrap_agent(agents["tester"])
    memory_save = _wrap_agent(agents["memory"], method="save_run")

    workflow.add_node("memory_init", memory_init)
    workflow.add_node("pm", pm_node)
    workflow.add_node("supervisor_pm", supervisor_node)
    workflow.add_node("frontend", frontend_node)
    workflow.add_node("supervisor_frontend", supervisor_node)
    workflow.add_node("drift_frontend", drift_node)
    workflow.add_node("tester", tester_node)
    workflow.add_node("supervisor_test", supervisor_node)
    workflow.add_node("memory_final", memory_save)
    workflow.add_node("final_package", _final_package_node)

    workflow.set_entry_point("memory_init")

    # Phase 1: PM
    workflow.add_edge("memory_init", "pm")
    workflow.add_edge("pm", "supervisor_pm")
    workflow.add_conditional_edges(
        "supervisor_pm",
        route_after_supervisor,
        {
            "frontend": "frontend",
            "pm": "pm",
            "memory_final": "memory_final",
        },
    )

    # Phase 2: Frontend (drift_frontend REJECT routes based on target_owner)
    workflow.add_edge("frontend", "supervisor_frontend")
    workflow.add_edge("supervisor_frontend", "drift_frontend")
    workflow.add_conditional_edges(
        "drift_frontend",
        route_after_supervisor,
        {
            "tester": "tester",
            "frontend": "frontend",
            "pm": "pm",
            "memory_final": "memory_final",
        },
    )

    # Phase 3: Tester (adversarial). REJECT routes back to frontend so
    # the producer sees the tester's findings and rewrites.
    workflow.add_edge("tester", "supervisor_test")
    workflow.add_conditional_edges(
        "supervisor_test",
        route_after_supervisor,
        {
            "final_package": "final_package",
            "tester": "tester",
            "memory_final": "memory_final",
        },
    )

    workflow.add_edge("final_package", "memory_final")
    workflow.add_edge("memory_final", END)

    return workflow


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