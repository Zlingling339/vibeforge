"""Routing conditions for workflow transitions.

These functions are called by LangGraph's conditional edges. They must
return ONLY the name of the next node. Any state updates (e.g. the new
retry count) are performed by the Agent itself *before* the conditional
edge fires, so the routing logic stays a pure read of state.

Fixes BUG-001 and BUG-014:

* ``retry_count`` is no longer incremented locally and then thrown away.
* Per-phase retry counts are stored in ``phase_retry_counts`` dict by
  the SupervisorAgent, which is what we read here.
"""

from typing import Literal, Optional

from vibeforge.engine.state import AgentState


PhaseKey = Literal["pm", "arch", "frontend", "test", "sketchpad"]

# Each phase has a fixed "owner" upstream node that should be re-run on REJECT.
PHASE_OWNER: dict[str, str] = {
    "pm": "pm",
    "arch": "architect",
    "frontend": "frontend",
    "test": "tester",
    "sketchpad": "sketchpad",
}

# Next node after PASS for each phase.
PHASE_SUCCESSOR: dict[str, str] = {
    "sketchpad": "human_confirm_sketch",
    "pm": "architect",
    "arch": "human_confirm_req_arch",
    "frontend": "tester",
    "test": "final_package",
}

DEFAULT_MAX_RETRIES = 3


def route_after_supervisor(state: AgentState) -> str:
    """
    Decide which node to execute next based on the supervisor signal.

    Args:
        state: Current workflow state.

    Returns:
        The name of the next node. The state itself is not mutated here.
    """
    signal = (state.get("supervisor_signal") or "PASS").upper()
    phase = state.get("current_phase", "") or ""
    phase_key = _phase_key(phase)
    max_retries = _resolve_max_retries(state)

    if signal == "PASS":
        return PHASE_SUCCESSOR.get(phase_key, "human_confirm_final")

    if signal == "REJECT":
        retries_for_phase = _phase_retry_count(state, phase_key)
        if retries_for_phase >= max_retries:
            return "human_confirm_final"
        # Stay in the same phase (retry the upstream owner).
        return PHASE_OWNER.get(phase_key, "human_confirm_final")

    # HALT or anything unexpected -> ask the human.
    return "human_confirm_final"


def should_continue(state: AgentState) -> bool:
    """Decide whether the workflow should keep streaming.

    Note: this helper is currently informational. LangGraph's actual
    termination is driven by ``route_after_supervisor`` returning END
    or a terminal node, and by edges from ``human_confirm_final``.
    """
    phase = (state.get("current_phase") or "").lower()
    if "final_confirmed" in phase or "final_package_done" in phase:
        return False

    signal = (state.get("supervisor_signal") or "PASS").upper()
    if signal == "HALT":
        return False
    return True


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _phase_key(phase: str) -> str:
    """Normalise a current_phase value to the canonical phase key.

    Examples:
        'pm_done' -> 'pm'
        'arch_done_supervised' -> 'arch'
        'frontend_done' -> 'frontend'
        'init' -> 'init'
    """
    if not phase:
        return "init"
    lowered = phase.lower()
    for key in PHASE_OWNER.keys():
        if key in lowered:
            return key
    return lowered


def _phase_retry_count(state: AgentState, phase_key: str) -> int:
    """Read the per-phase retry count from state, defaulting to 0."""
    counts: Optional[dict] = state.get("phase_retry_counts")  # type: ignore[assignment]
    if not counts:
        return 0
    try:
        return int(counts.get(phase_key, 0))
    except (TypeError, ValueError):
        return 0


def _resolve_max_retries(state: AgentState) -> int:
    """Resolve the maximum retries allowed, allowing override via state."""
    raw = state.get("max_retries")  # type: ignore[arg-type]
    try:
        return int(raw) if raw is not None else DEFAULT_MAX_RETRIES
    except (TypeError, ValueError):
        return DEFAULT_MAX_RETRIES
