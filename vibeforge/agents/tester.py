"""Tester Agent - Creates test plan and test cases."""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import as_text
from vibeforge.agents.pm import _collect_rejections, _build_user_message, _consume_human_feedback


TESTER_SYSTEM_PROMPT = """You are an expert QA Engineer. Your task is to create a comprehensive test plan and test cases based on the PRD and technical architecture.

Your test plan must include:
1. **Test Strategy**: Approach, scope, priorities
2. **Test Cases**: Each with clear steps, expected results
3. **Coverage Matrix**: Mapping tests to acceptance criteria
4. **Edge Cases**: Boundary conditions, error scenarios
5. **Test Data**: Required fixtures and mocks
6. **Automation Suggestions**: What should be automated

Critical rules:
- Every acceptance criterion MUST have corresponding test(s)
- Test cases must be specific and reproducible
- Include both positive and negative test cases
- Specify exact expected outcomes, not vague "should work"
- Consider performance and security testing

Output format:
# Test Plan

## Test Strategy
...

## Test Cases
TC-1: [Title]
- **Preconditions:**
- **Steps:**
- **Expected Result:**

## Coverage Matrix
| AC | Test Case(s) |
|----|--------------|"""


class TesterAgent(BaseAgent):
    """Test Developer Agent that creates test plans and cases."""
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="TesterAgent", **kwargs)
    
    def run(self, state: AgentState) -> Command:
        """
        Generate test plan based on PRD and tech stack.
        
        Args:
            state: Current workflow state
            
        Returns:
            Command with test_plan content and phase update
        """
        prd = state.get("prd", "")
        tech_stack = state.get("tech_stack", "")
        human_feedback = state.get("human_feedback", "")

        # BUG-013 fix: O(1) lookup.
        previous_rejections = _collect_rejections(state, "test_plan")

        # Build prompt
        preamble = f"""Create a comprehensive test plan based on the PRD and technical architecture:

## Product Requirements
{prd}

## Technical Architecture
{tech_stack}"""

        user_message = _build_user_message(preamble, previous_rejections, human_feedback)
        
        messages = self._format_messages(TESTER_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        # NOTE: do NOT reset retry_count here. See BUG-009/014.
        # BUG-015 fix: consume-and-clear human_feedback.
        # BUG-016 fix: coerce non-str to "".
        _, clear_cmd = _consume_human_feedback(state)
        merged = {
            **clear_cmd.update,
            "test_plan": as_text(response, field="test_plan"),
            "current_phase": "test_done",
        }
        return Command(update=merged)
