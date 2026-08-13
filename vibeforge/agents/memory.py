"""Memory Agent - Manages historical context and project memory."""

import json
from pathlib import Path
from typing import Optional, Dict, Any

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState


class MemoryAgent(BaseAgent):
    """
    Memory Agent that manages project history and context.

    This agent can:
    - Save project state to disk
    - Load previous project context
    - Inject historical context into new sessions

    The ``memory_dir`` is provided via ``**extra_config`` from BaseAgent,
    so the BaseAgent signature remains compatible for all other agents.
    """

    def __init__(
        self,
        *args,
        memory_dir: str = ".vibeforge/memory",
        **kwargs,
    ):
        super().__init__(*args, name="MemoryAgent", **kwargs)
        self.memory_dir = Path(memory_dir)

    def run(self, state: AgentState) -> Command:
        """
        Initialize context from memory.

        Args:
            state: Current workflow state

        Returns:
            Command with injected historical context
        """
        # Try to load previous context
        previous_context = self._load_previous_context()

        updates: Dict[str, Any] = {
            "current_phase": "memory_init_done"
        }

        if previous_context:
            # Inject previous context into state ONLY when the current
            # session hasn't already supplied a value (avoid clobbering).
            if not state.get("core_intent") and previous_context.get("core_intent"):
                updates["core_intent"] = previous_context["core_intent"]

            if not state.get("prd") and previous_context.get("prd"):
                updates["prd"] = previous_context["prd"]

            if not state.get("tech_stack") and previous_context.get("tech_stack"):
                updates["tech_stack"] = previous_context["tech_stack"]

            if not state.get("test_plan") and previous_context.get("test_plan"):
                updates["test_plan"] = previous_context["test_plan"]

            # Add note about loaded context
            updates["human_feedback"] = (
                f"[Context loaded from previous session]\n{previous_context.get('summary', '')}"
            )

        return Command(update=updates)

    def save_run(self, state: AgentState) -> Command:
        """
        Save current state to memory.

        Args:
            state: Current workflow state

        Returns:
            Command acknowledging save
        """
        try:
            self._save_context(state)
        except OSError as e:
            # Don't crash the workflow if disk write fails
            return Command(update={
                "current_phase": "memory_save_failed",
                "iteration_log": list(state.get("iteration_log", [])) + [{
                    "timestamp": _now_iso(),
                    "agent": "memory",
                    "action": "WARN",
                    "target_doc": "memory",
                    "reason": f"Save failed: {e}",
                    "resolution": "Continuing without persisting memory.",
                }]
            })
        return Command(update={"current_phase": "memory_saved"})

    def _load_previous_context(self) -> Optional[Dict[str, Any]]:
        """Load previous project context if exists."""
        context_file = self.memory_dir / "context.json"

        if not context_file.exists():
            return None

        try:
            with open(context_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return None

    def _save_context(self, state: AgentState) -> None:
        """Save current state to memory."""
        self.memory_dir.mkdir(parents=True, exist_ok=True)

        context = {
            "user_query": state.get("user_query", ""),
            "core_intent": state.get("core_intent", ""),
            "prd": state.get("prd", ""),
            "tech_stack": state.get("tech_stack", ""),
            "test_plan": state.get("test_plan", ""),
            "frontend_code": state.get("frontend_code", ""),
            "iteration_log": list(state.get("iteration_log", [])),
            "summary": self._generate_summary(state),
        }

        # Write atomically: write to .tmp then rename
        context_file = self.memory_dir / "context.json"
        tmp_file = context_file.with_suffix(".json.tmp")
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(context, f, indent=2, ensure_ascii=False)
        tmp_file.replace(context_file)

        # Save individual documents
        output_dir = self.memory_dir / "documents"
        output_dir.mkdir(parents=True, exist_ok=True)

        docs = [
            ("PRD.md", state.get("prd", "")),
            ("TechStack.md", state.get("tech_stack", "")),
            ("TestPlan.md", state.get("test_plan", "")),
            ("Frontend.md", state.get("frontend_code", "")),
        ]

        for filename, content in docs:
            if content:
                with open(output_dir / filename, "w", encoding="utf-8") as f:
                    f.write(content)

    def _generate_summary(self, state: AgentState) -> str:
        """Generate a brief summary of the project."""
        summary_parts = []

        if state.get("core_intent"):
            summary_parts.append(f"Intent: {state['core_intent'][:100]}")

        if state.get("prd"):
            summary_parts.append("PRD: Complete")

        if state.get("tech_stack"):
            summary_parts.append("Architecture: Defined")

        if state.get("frontend_code"):
            summary_parts.append("Frontend: Implemented")

        if state.get("test_plan"):
            summary_parts.append("Tests: Defined")

        if state.get("iteration_log"):
            log = state["iteration_log"]
            rejections = sum(1 for e in log if e.get("action") == "REJECT")
            if rejections:
                summary_parts.append(f"Rejections: {rejections}")

        return " | ".join(summary_parts) if summary_parts else "New project"


def _now_iso() -> str:
    """Return current UTC time in ISO format."""
    from datetime import datetime
    return datetime.now().isoformat()
