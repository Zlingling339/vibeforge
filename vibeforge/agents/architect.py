"""Architect Agent - Creates Technical Stack and Architecture Document."""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import as_text
from vibeforge.agents.pm import _collect_rejections, _build_user_message, _consume_human_feedback


ARCHITECT_SYSTEM_PROMPT = """You are an expert Software Architect. Your task is to create a detailed technical design document based on the Product Requirements Document.

Your technical document must include:
1. **Tech Stack**: Specific technologies, frameworks, versions
2. **Component Architecture**: Component tree with responsibilities
3. **Data Flow**: How data moves through the system
4. **API Design**: Endpoints, request/response formats (if applicable)
5. **Code Artifacts**: Minimal code skeletons for key components
6. **Security Considerations**: Auth, data protection
7. **Scalability Notes**: How system can grow

Critical rules:
- Every component MUST map to a PRD acceptance criterion
- Data flow must be explicit and traceable
- Provide concrete code examples, not just descriptions
- Consider maintainability and testability
- Choose proven, production-ready technologies

Output ONLY the technical document in Markdown format. Start with "# Technical Stack & Architecture" """


class ArchitectAgent(BaseAgent):
    """Software Architect Agent that generates technical designs."""
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="ArchitectAgent", **kwargs)
    
    def run(self, state: AgentState) -> Command:
        """
        Generate technical design based on PRD.
        
        Args:
            state: Current workflow state
            
        Returns:
            Command with tech_stack content and phase update
        """
        prd = state.get("prd", "")
        human_feedback = state.get("human_feedback", "")

        # BUG-013 fix: O(1) lookup via the rejection_feedback index.
        previous_rejections = _collect_rejections(state, "tech_stack")

        # Build prompt
        preamble = f"""Create a comprehensive technical architecture document based on this PRD:

{prd}"""

        user_message = _build_user_message(preamble, previous_rejections, human_feedback)
        
        messages = self._format_messages(ARCHITECT_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        # NOTE: do NOT reset retry_count here. See BUG-009/014.
        # BUG-015 fix: consume-and-clear human_feedback so it doesn't
        # leak into the next phase.
        _, clear_cmd = _consume_human_feedback(state)
        merged = {
            **clear_cmd.update,
            "tech_stack": as_text(response, field="tech_stack"),
            "current_phase": "arch_done",
        }
        return Command(update=merged)
