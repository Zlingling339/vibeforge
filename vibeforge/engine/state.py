"""Global state definitions for LangGraph workflow."""

from typing import TypedDict, List, Literal, Optional
from pydantic import BaseModel, Field


class IterationEntry(TypedDict):
    """Single entry in the iteration log."""
    timestamp: str
    agent: str
    action: str  # PASS, REJECT, HALT, USER_DECISION, WARN
    target_doc: Optional[str]
    reason: str
    resolution: str


class AgentState(TypedDict):
    """
    Global state for the LangGraph workflow.

    All agents share and update this state through the workflow.
    """
    # Document contents (Markdown strings)
    prd: str  # Product Requirements Document
    tech_stack: str  # Technical Stack & Architecture
    frontend_code: str  # Frontend implementation as JSON manifest (Task 4)
    frontend_file_count: int  # Number of files in the manifest (Task 4)
    test_plan: str  # Test Plan
    iteration_log: List[IterationEntry]

    # Flow control
    current_phase: str  # pm, frontend, test, final, etc.
    supervisor_signal: str  # PASS, REJECT, HALT
    retry_count: int  # Legacy retry counter (superseded by phase_retry_counts)
    user_decisions: List[str]  # User decision history

    # Memory
    core_intent: str  # Core intent (set by memory_init or passed through)

    # User input and confirmation
    user_query: str  # Initial requirement
    human_feedback: str  # User feedback for continuation after pause

    # Final deliverables
    final_package: str  # Aggregated complete delivery package

    # Sketchpad output (legacy — retained for backwards compat)
    sketch_content: str  # Raw sketchpad output before extraction

    # Per-phase retry tracking (fix for BUG-009/014).
    # Maps phase key -> retry count. Replaces the single shared
    # ``retry_count`` field which was being reset on every Agent run.
    phase_retry_counts: dict  # type: ignore[type-arg]

    # Per-target rejection feedback (fix for BUG-013).
    # SupervisorAgent appends a reason here on every REJECT; agents read
    # the list for their own target_doc rather than re-scanning the entire
    # iteration_log on every retry. Previously this was an O(n) scan of the
    # log per agent per retry, i.e. O(n²) over a long workflow.
    rejection_feedback: dict  # type: ignore[type-arg]

    # BUG-025: per-element interaction manifest emitted by FrontendAgent.
    # Maps file_path -> list of {element_id, handler, wired_to_prd_clause}.
    # The DriftCheckerAgent uses this to verify every PRD-listed
    # interactive element has a real handler wired up.
    interaction_audit: dict  # type: ignore[type-arg]

    # BUG-031: written by DriftCheckerAgent on REJECT. Read by
    # ``route_after_supervisor`` to decide whether to route back to
    # ``pm`` (PRD gap), ``frontend`` (frontend gap), or ``both``.
    drift_target_owner: Optional[str]  # "pm" | "frontend" | "both" | None


class AgentStateModel(BaseModel):
    """Pydantic model for state validation and serialization."""
    prd: str = ""
    tech_stack: str = ""
    frontend_code: str = ""
    frontend_file_count: int = 0
    test_plan: str = ""
    iteration_log: List[dict] = Field(default_factory=list)
    current_phase: str = "init"
    supervisor_signal: str = "PASS"
    retry_count: int = 0
    user_decisions: List[str] = Field(default_factory=list)
    core_intent: str = ""
    user_query: str = ""
    human_feedback: str = ""
    final_package: str = ""
    sketch_content: str = ""
    phase_retry_counts: dict = Field(default_factory=dict)  # type: ignore[type-arg]
    rejection_feedback: dict = Field(default_factory=dict)  # type: ignore[type-arg]
    interaction_audit: dict = Field(default_factory=dict)  # type: ignore[type-arg]
    drift_target_owner: Optional[str] = None

    def to_typed_dict(self) -> AgentState:
        """Convert to TypedDict for LangGraph compatibility."""
        return AgentState(
            prd=self.prd,
            tech_stack=self.tech_stack,
            frontend_code=self.frontend_code,
            frontend_file_count=self.frontend_file_count,
            test_plan=self.test_plan,
            iteration_log=[IterationEntry(**e) for e in self.iteration_log],
            current_phase=self.current_phase,
            supervisor_signal=self.supervisor_signal,
            retry_count=self.retry_count,
            user_decisions=self.user_decisions,
            core_intent=self.core_intent,
            user_query=self.user_query,
            human_feedback=self.human_feedback,
            final_package=self.final_package,
            sketch_content=self.sketch_content,
            phase_retry_counts=self.phase_retry_counts,
            rejection_feedback=self.rejection_feedback,
            interaction_audit=self.interaction_audit,
            drift_target_owner=self.drift_target_owner,
        )

    @classmethod
    def from_typed_dict(cls, state: AgentState) -> "AgentStateModel":
        """Create from TypedDict."""
        return cls(
            prd=state.get("prd", ""),
            tech_stack=state.get("tech_stack", ""),
            frontend_code=state.get("frontend_code", ""),
            frontend_file_count=state.get("frontend_file_count", 0),
            test_plan=state.get("test_plan", ""),
            iteration_log=state.get("iteration_log", []),
            current_phase=state.get("current_phase", "init"),
            supervisor_signal=state.get("supervisor_signal", "PASS"),
            retry_count=state.get("retry_count", 0),
            user_decisions=state.get("user_decisions", []),
            core_intent=state.get("core_intent", ""),
            user_query=state.get("user_query", ""),
            human_feedback=state.get("human_feedback", ""),
            final_package=state.get("final_package", ""),
            sketch_content=state.get("sketch_content", ""),
            phase_retry_counts=state.get("phase_retry_counts", {}),
            rejection_feedback=state.get("rejection_feedback", {}),
            interaction_audit=state.get("interaction_audit", {}),
            drift_target_owner=state.get("drift_target_owner"),
        )
