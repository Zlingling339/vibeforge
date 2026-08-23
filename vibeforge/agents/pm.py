"""Product Manager Agent - Creates Product Requirements Document.

The prompt string lives in ``vibeforge/agents/prompts/pm.py`` so users
can repurpose the framework without touching this file.

v3: emits both ``PRD.md`` (full requirements + Screen Inventory) and a
short ``TechStack.md`` (≤500 words) in the same response. The downstream
frontend agent reads PRD; the user reads TechStack.md to validate the
chosen technology stack.
"""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import as_text
from vibeforge.agents.prompts.pm import PM_SYSTEM_PROMPT  # noqa: F401 (re-export)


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
        if entry.get("agent") in ("supervisor", "drift_checker")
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
    """Compose the common user_message tail used by all producer agents."""
    return (
        preamble
        + _format_previous_rejections(rejections)
        + _format_user_feedback(human_feedback)
    )


class PMAgent(BaseAgent):
    """Product Manager Agent that generates structured PRDs."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="PMAgent", **kwargs)

    def run(self, state: AgentState) -> Command:
        """Generate PRD based on user query.

        v3: sketchpad removed — ``core_intent`` is no longer
        pre-extracted, the user query is the only input the PM needs.
        """
        user_query = state.get("user_query", "")
        human_feedback = state.get("human_feedback", "")

        previous_rejections = _collect_rejections(state, "prd")

        preamble = f"""Create a comprehensive Product Requirements Document AND a short Tech Stack document from this user idea.

## User's Initial Idea
{user_query}

Remember: you must output TWO markdown documents:
1. The full PRD (sections 1-9 below)
2. A short `## Tech Stack` section at the very end (≤500 words) covering framework, language, key libraries, state management, build tool, and run command.

Use first-principles reasoning — derive the simplest design that solves the user's actual problem."""

        user_message = _build_user_message(preamble, previous_rejections, human_feedback)

        messages = self._format_messages(PM_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        raw_response = as_text(response, field="prd")
        prd_text, tech_stack_text = self._split_prd_and_tech_stack(raw_response)

        _, clear_cmd = _consume_human_feedback(state)
        merged = {
            **clear_cmd.update,
            "prd": prd_text,
            "tech_stack": tech_stack_text,
            "current_phase": "pm_done",
            "drift_target_owner": None,
        }
        return Command(update=merged)

    @staticmethod
    def _split_prd_and_tech_stack(raw: str) -> tuple[str, str]:
        """Split the PM's combined output into the PRD and Tech Stack sections.

        The PM emits a PRD followed by a ``## Tech Stack`` heading.
        We split on that heading and return (prd, tech_stack). If no
        Tech Stack heading is found the entire text is the PRD.
        """
        import re
        tech_marker = re.search(
            r"(?:^|\n)(#{1,3}\s*Tech(?:nical)?\s+[Ss]tack[#\s]*)\n",
            raw,
            flags=re.MULTILINE,
        )
        if not tech_marker:
            return raw, ""
        tech_start = tech_marker.end()
        prd_text = raw[: tech_marker.start()].strip()
        tech_stack_text = raw[tech_start:].strip()
        return prd_text, tech_stack_text