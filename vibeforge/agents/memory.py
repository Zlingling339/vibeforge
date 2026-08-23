"""Memory Agent - Manages historical context and project memory."""

import json
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState

logger = logging.getLogger("vibeforge.memory")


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
        """Load previous project context if exists.

        BUG-023 fix: refusing to load context.json that is older than 1
        hour. Fresh user queries should not be polluted by stale
        artefacts from a previous run that may have a different user
        intent. For genuinely long-running workflows that need to
        resume across restarts, persistent resume should use the
        LangGraph checkpoint (``SqliteSaver``) — not a global file
        that mutates between runs.
        """
        context_file = self.memory_dir / "context.json"

        if not context_file.exists():
            return None

        # Skip stale context. Use file mtime as a proxy for "age".
        try:
            age_seconds = context_file.stat().st_mtime and (
                __import__("time").time() - context_file.stat().st_mtime
            )
        except OSError:
            return None
        if age_seconds is None or age_seconds > 3600:
            logger.info(
                "BUG-023: skipping stale memory context.json (%.0fs old)", age_seconds or 0,
            )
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

        # v3: tech_stack is now embedded in the PRD as a final section;
        # still keep a standalone TechStack.md when present (legacy /
        # optional). Frontend.md is the JSON manifest.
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

        # v3: emit CorrectiveLog.md — every drift_checker / supervisor
        # REJECT recorded in iteration_log, in chronological order, with
        # the recommendation that was passed back upstream. Lets the
        # user audit *why* a run took N retries without re-running.
        corrective = self._build_corrective_log(state)
        if corrective:
            with open(output_dir / "CorrectiveLog.md", "w", encoding="utf-8") as f:
                f.write(corrective)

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

    def _build_corrective_log(self, state: AgentState) -> str:
        """Format every REJECT entry from iteration_log into a markdown audit.

        Each entry: timestamp | agent | target_doc | reason | resolution.
        Returns empty string when no rejections occurred (skip the file).
        """
        log = state.get("iteration_log") or []
        rejections = [e for e in log if e.get("action") == "REJECT"]
        if not rejections:
            return ""

        lines: List[str] = [
            "# Corrective Log",
            "",
            "This document captures every quality-gate REJECT during the",
            "run, in chronological order. Use it to audit *why* the",
            "framework spent N attempts on a particular phase.",
            "",
            f"Total rejections: **{len(rejections)}**",
            "",
        ]

        for idx, entry in enumerate(rejections, 1):
            ts = entry.get("timestamp", "")
            agent = entry.get("agent", "?")
            target = entry.get("target_doc", "?")
            reason = entry.get("reason", "")
            resolution = entry.get("resolution", "")
            lines.append(f"## {idx}. {ts} | {agent} | {target}")
            lines.append("")
            if reason:
                lines.append(f"**Reason**: {reason}")
            if resolution:
                lines.append("")
                lines.append(f"**Resolution (passed upstream)**: {resolution}")
            lines.append("")
            lines.append("---")
            lines.append("")

        return "\n".join(lines).rstrip() + "\n"


def _now_iso() -> str:
    """Return current UTC time in ISO format."""
    from datetime import datetime
    return datetime.now().isoformat()
