"""Routing conditions for workflow transitions.

These functions are called by LangGraph's conditional edges. They must
return ONLY the name of the next node. Any state updates (e.g. the new
retry count) are performed by the Agent itself *before* the conditional
edge fires, so the routing logic stays a pure read of state.

v3: 简化拓扑（仅 pm/frontend/test 三个 producer），drift_frontend 通过
``drift_target_owner`` 决定 REJECT 时是回到 PM 还是 frontend。
"""

from typing import Literal, Optional

from vibeforge.engine.state import AgentState


PhaseKey = Literal["pm", "frontend", "test"]

# Each phase has a fixed "owner" upstream node that should be re-run on REJECT.
# frontend and test have their own explicit routing branches in
# route_after_supervisor; this map is the fallback for other phases.
PHASE_OWNER: dict[str, str] = {
    "pm": "pm",
}

# Next node after PASS for each phase.
PHASE_SUCCESSOR: dict[str, str] = {
    "pm": "frontend",
    "frontend": "tester",
    "test": "final_package",
}

DEFAULT_MAX_RETRIES = 3


def route_after_supervisor(state: AgentState) -> str:
    """
    Decide which node to execute next based on the supervisor signal.

    v3: drift_frontend / supervisor_frontend write ``drift_target_owner``
    when REJECT. For frontend phase REJECT we honor it: ``"pm"`` routes
    back to PM, ``"both"`` to PM (which then drives a fresh frontend
    run via the normal edge), ``"frontend"`` (or unset) stays in frontend.
    """
    signal = (state.get("supervisor_signal") or "PASS").upper()
    phase = state.get("current_phase", "") or ""
    phase_key = _phase_key(phase)
    max_retries = _resolve_max_retries(state)

    if signal == "PASS":
        return PHASE_SUCCESSOR.get(phase_key, "memory_final")

    if signal == "REJECT":
        retries_for_phase = _phase_retry_count(state, phase_key)
        if retries_for_phase >= max_retries:
            return "memory_final"

        # v3: honor drift_target_owner for the frontend phase so PRD
        # issues route to PM instead of forcing frontend to guess.
        if phase_key == "frontend":
            target_owner = (state.get("drift_target_owner") or "").strip().lower()
            if target_owner in ("pm", "both"):
                return "pm"
            # default for frontend REJECT without target_owner = frontend
            return "frontend"

        # Test phase: REJECT means the test plan is inadequate.
        # Route back to the tester so it revises its review.
        if phase_key == "test":
            return "tester"

        return PHASE_OWNER.get(phase_key, "memory_final")

    # HALT or anything unexpected -> jump to final memory save.
    return "memory_final"


def should_continue(state: AgentState) -> bool:
    """Decide whether the workflow should keep streaming.

    Informational only — LangGraph's actual termination is driven by
    ``route_after_supervisor`` returning END or a terminal node.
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


_PHASE_KEYS = ("pm", "frontend", "test", "arch", "sketchpad")


def _phase_key(phase: str) -> str:
    """Normalise a current_phase value to the canonical phase key.

    Examples:
        'pm_done'     -> 'pm'
        'frontend_done' -> 'frontend'
        'frontend_done_supervised'           -> 'frontend'
        'frontend_done_supervised_drift_checked' -> 'frontend'
        'test_done'   -> 'test'
        'init'        -> 'init'

    BUG-029 fix: previously relied on PHASE_OWNER.keys() for substring matching,
    which silently failed for 'frontend_done' / 'test_done' (only 'pm' was in
    PHASE_OWNER).
    BUG-034 fix: previously also failed for compound suffixes like
    ``frontend_done_supervised`` and ``*_drift_checked`` produced after the
    supervisor + drift nodes added their suffixes. Now iterates an explicit
    list of known phase keys (not PHASE_OWNER) and strips the trailing
    ``_done_supervised[_drift_checked]`` chain so every supervisor / drift
    outcome resolves to the same canonical key.
    """
    if not phase:
        return "init"
    lowered = phase.lower()
    # Strip chained producer suffixes. Order matters: longest suffix first
    # so we never strip only "_done" and leave "_supervised_drift_checked".
    for suffix in ("_done_supervised_drift_checked", "_done_supervised", "_done"):
        if lowered.endswith(suffix):
            lowered = lowered[: -len(suffix)]
            break
    for key in _PHASE_KEYS:
        if lowered == key or lowered.startswith(f"{key}_"):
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