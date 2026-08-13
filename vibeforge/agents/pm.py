"""Product Manager Agent - Creates Product Requirements Document."""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import as_text


PM_SYSTEM_PROMPT = """You are an expert Product Manager. Your task is to create a comprehensive, well-structured Product Requirements Document (PRD).

Your PRD must include:
1. **Product Vision**: High-level purpose and value proposition
2. **User Stories (US)**: Each with clear acceptance criteria
3. **Functional Requirements**: What the system must do
4. **Non-Functional Requirements**: Performance, security, usability
5. **Edge Cases**: Error handling, boundary conditions
6. **Success Metrics**: How to measure success

Critical rules:
- Each acceptance criterion must be quantifiable and testable
- Cover both happy path AND edge cases
- Use "Given... When... Then..." format for acceptance criteria
- Map each user story to specific features
- Be specific about data, not vague about behavior

Output ONLY the PRD in Markdown format. Start with "# Product Requirements Document" """


class PMAgent(BaseAgent):
    """Product Manager Agent that generates structured PRDs."""
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="PMAgent", **kwargs)
    
    def run(self, state: AgentState) -> Command:
        """
        Generate PRD based on user query and core intent.
        
        Args:
            state: Current workflow state
            
        Returns:
            Command with prd content and phase update
        """
        user_query = state.get("user_query", "")
        core_intent = state.get("core_intent", "")
        sketch_content = state.get("sketch_content", "")
        human_feedback = state.get("human_feedback", "")

        # BUG-013 fix: read prior rejection reasons from the indexed dict
        # rather than scanning the full iteration_log (O(1) vs O(n)).
        # We keep the iteration_log scan as a fallback for safety.
        previous_rejections = _collect_rejections(state, "prd")
        
        # Build prompt
        preamble = f"""Create a comprehensive Product Requirements Document.

## User's Initial Idea
{user_query}

## Core Intent (from sketchpad)
{core_intent}

## Sketchpad Notes
{sketch_content}"""

        user_message = _build_user_message(preamble, previous_rejections, human_feedback)
        
        messages = self._format_messages(PM_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        # NOTE: do NOT reset retry_count here. Retry accounting is
        # owned by route_after_supervisor and SupervisorAgent.
        # See BUG-009/014.
        # BUG-015 fix: consume human_feedback once; clear immediately
        # so it doesn't leak into the next agent.
        # BUG-016 fix: coerce non-str to "".
        _, clear_cmd = _consume_human_feedback(state)
        merged = {**clear_cmd.update, "prd": as_text(response, field="prd"), "current_phase": "pm_done"}
        return Command(update=merged)


def _consume_human_feedback(state: AgentState) -> tuple[str, Command]:
    """Read ``human_feedback`` and schedule a clear-on-write update.

    BUG-015: previously every producer agent appended
    ``## User Feedback`` to its prompt and never cleared the field, so
    a piece of feedback intended for, say, the Architect would silently
    leak into PM on the next pass (or vice versa). We now return both
    the consumed value and a Command fragment that callers merge into
    their own updates, so the field resets exactly once, immediately
    after it's been read.

    Returns:
        (feedback_text, clear_command) where ``clear_command`` is intended
        to be merged into the Agent's final ``Command(update=...)``.
    """
    feedback = state.get("human_feedback") or ""
    if not feedback:
        return "", Command(update={})
    return str(feedback), Command(update={"human_feedback": ""})


def _collect_rejections(state: AgentState, target_doc: str) -> list:
    """Collect rejection reasons for a target document.

    BUG-013: prefer the indexed ``rejection_feedback`` dict written by
    the SupervisorAgent. Fall back to scanning ``iteration_log`` for any
    entries that pre-date the introduction of the index.
    """
    indexed = state.get("rejection_feedback") or {}
    if indexed:
        bucket = indexed.get(target_doc)
        if bucket:
            return [str(b.get("reason", "")) for b in bucket if b.get("reason")]

    log = state.get("iteration_log") or []
    return [
        str(entry.get("reason", ""))
        for entry in log
        if entry.get("agent") == "supervisor"
        and entry.get("action") == "REJECT"
        and entry.get("target_doc") == target_doc
    ]


def _format_rejections(previous_rejections: list) -> str:
    """Render the rejection list into a prompt-ready string."""
    if not previous_rejections:
        return ""
    return "\n".join(
        f"- {r}" for r in previous_rejections if r
    )


def _format_previous_rejections(rejections: list) -> str:
    """Render rejections as ## Previous Rejections section for prompts."""
    body = _format_rejections(rejections)
    if not body:
        return ""
    return f"""

## Previous Rejections (please address these issues)
{body}"""


def _format_user_feedback(feedback: str) -> str:
    """Render the human_feedback section for prompts."""
    if not feedback:
        return ""
    return f"""

## User Feedback (incorporate this)
{feedback}"""


def _build_user_message(preamble: str, rejections: list, human_feedback: str = "") -> str:
    """Compose the common user_message tail used by all 4 producer agents."""
    return (
        preamble
        + _format_previous_rejections(rejections)
        + _format_user_feedback(human_feedback)
    )
