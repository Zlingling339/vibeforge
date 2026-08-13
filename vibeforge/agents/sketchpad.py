"""Sketchpad Agent - Extracts core intent from user query."""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState


SKETCHPAD_SYSTEM_PROMPT = """You are a Product Sketchpad Agent. Your task is to quickly understand the user's idea and extract its core intent.

Key responsibilities:
1. Listen carefully to the user's initial idea/concept
2. Extract the core intent - what's the fundamental problem being solved
3. Identify key user stories or use cases
4. Note any explicit or implied constraints
5. Keep it concise but comprehensive

Output format:
- Core Intent: One sentence describing the fundamental purpose
- Key Features: 3-5 bullet points of essential features
- Target Users: Who is this for
- Success Metrics: How would we know this succeeded
- Initial Assumptions: What we're assuming about the problem

Be concise and direct. Focus on the essence."""


class SketchpadAgent(BaseAgent):
    """Agent that extracts core intent from user query before formal requirements."""
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="SketchpadAgent", **kwargs)
    
    def run(self, state: AgentState) -> Command:
        """
        Extract core intent from user query.
        
        Args:
            state: Current workflow state containing user_query
            
        Returns:
            Command with core_intent and sketch_content updates
        """
        user_query = state.get("user_query", "")
        human_feedback = state.get("human_feedback", "")
        
        # Build the prompt
        if human_feedback:
            user_message = f"""User provided feedback. Please refine the core intent extraction.

Original Query: {user_query}
User Feedback: {human_feedback}

Please provide an updated extraction."""
        else:
            user_message = f"""Extract the core intent from this idea:

{user_query}"""
        
        messages = self._format_messages(
            SKETCHPAD_SYSTEM_PROMPT,
            user_message,
            state
        )
        
        response = self._invoke_llm(messages)
        
        # Extract core intent from response (first "Core Intent:" line)
        core_intent = ""
        for line in response.split("\n"):
            if line.strip().startswith("Core Intent:"):
                core_intent = line.split("Core Intent:", 1)[1].strip()
                break
        
        # If no explicit core intent line, use first meaningful sentence
        if not core_intent:
            for line in response.split("\n"):
                if line.strip() and not line.strip().startswith("#"):
                    core_intent = line.strip()
                    break
        
        return Command(update={
            "sketch_content": response,
            "core_intent": core_intent or user_query[:100],
            "current_phase": "sketchpad_done"
        })
