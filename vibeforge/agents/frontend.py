"""Frontend Agent - Implements frontend code based on tech stack."""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import as_text
from vibeforge.agents.pm import _collect_rejections, _build_user_message, _consume_human_feedback


FRONTEND_SYSTEM_PROMPT = """You are an expert Frontend Developer. Your task is to implement production-ready frontend code based on the technical architecture.

Your implementation must include:
1. **Complete Component Code**: Full implementation, not stubs
2. **Proper Error Handling**: Try-catch, loading states, error boundaries
3. **Type Safety**: TypeScript types or prop validation
4. **Responsive Design**: Mobile considerations
5. **Accessibility**: ARIA labels, keyboard navigation
6. **State Management**: Proper state handling pattern

Critical rules:
- Code must be complete and runnable (or clearly marked as template)
- Follow the tech stack's specified framework and patterns
- Match the acceptance criteria exactly
- Include necessary imports and dependencies
- Use meaningful naming and comments for clarity

Output format:
```language
// File: src/components/ComponentName.tsx
import ...
// implementation...
```"""


class FrontendAgent(BaseAgent):
    """Frontend Developer Agent that implements frontend code."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="FrontendAgent", **kwargs)

    def run(self, state: AgentState) -> Command:
        """
        Implement frontend code based on tech stack and PRD.

        Args:
            state: Current workflow state

        Returns:
            Command with frontend_code content and phase update
        """
        prd = state.get("prd", "")
        tech_stack = state.get("tech_stack", "")
        human_feedback = state.get("human_feedback", "")

        # BUG-013 fix: O(1) lookup.
        previous_rejections = _collect_rejections(state, "frontend_code")

        # Build prompt
        preamble = f"""Implement frontend code based on the PRD and technical architecture:

## Product Requirements
{prd}

## Technical Architecture
{tech_stack}"""

        user_message = _build_user_message(preamble, previous_rejections, human_feedback)

        messages = self._format_messages(FRONTEND_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        # BUG-002 fix: actually store the generated code in state.
        # Previously the frontend_code field was missing, so the rest of
        # the workflow (supervisor, final_package) had nothing to inspect.
        # BUG-015 fix: consume-and-clear human_feedback.
        # BUG-016 fix: coerce None/other non-str to "" so we never silently
        # overwrite a previously-valid artefact with a None.
        _, clear_cmd = _consume_human_feedback(state)
        merged = {
            **clear_cmd.update,
            "frontend_code": as_text(response, field="frontend_code"),
            "current_phase": "frontend_done",
        }
        return Command(update=merged)
