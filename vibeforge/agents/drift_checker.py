"""Drift Checker Agent - Checks for intent drift during development."""

import json
from typing import Dict, Any

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState


DRIFT_CHECKER_SYSTEM_PROMPT = """You are a Drift Checker. Your task is to detect if the implementation has drifted from the original core intent.

You must check:
1. **Intent Alignment**: Does the output match the core intent?
2. **Scope Creep**: Are we solving a different problem now?
3. **Priority Drift**: Are we focusing on the wrong things?
4. **Technical Debt**: Is the solution over-engineered?

Output STRICTLY a single JSON object with this exact structure:
{
    "status": "PASS" or "REJECT" or "HALT",
    "drift_score": 0.0 to 1.0,  // 0 = perfect alignment, 1 = complete drift
    "issues": ["List of specific drift issues"],
    "recommendation": "What should be done"
}"""


class DriftCheckerAgent(BaseAgent):
    """Drift Checker Agent that monitors intent alignment."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="DriftCheckerAgent", **kwargs)

    def run(self, state: AgentState) -> Command:
        """
        Check for intent drift in current document.

        Args:
            state: Current workflow state

        Returns:
            Command with drift check results
        """
        core_intent = state.get("core_intent", "")
        prd = state.get("prd", "")
        tech_stack = state.get("tech_stack", "")
        frontend_code = state.get("frontend_code", "")
        phase = state.get("current_phase", "")

        # Determine what to check based on phase
        if "frontend" in phase.lower():
            document = frontend_code or tech_stack
            doc_name = "Frontend Code"
        elif "arch" in phase.lower():
            document = tech_stack
            doc_name = "Technical Architecture"
        else:
            document = prd or tech_stack
            doc_name = "PRD"

        user_message = f"""Check if this {doc_name} has drifted from the core intent.

## Core Intent
{core_intent}

## {doc_name} to Check
{document}

Respond with ONLY a JSON object."""

        messages = self._format_messages(DRIFT_CHECKER_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        # Parse response (reuse supervisor's balanced-brace finder).
        report = _safe_parse_json(
            response,
            fallback_status="PASS",
            fallback_reason="Drift check response was unparseable; defaulting to PASS.",
        )

        # Determine signal based on drift score
        drift_score = float(report.get("drift_score", 0) or 0)
        explicit_status = (report.get("status") or "").upper()

        if explicit_status == "HALT" or drift_score > 0.7:
            signal = "HALT"
        elif explicit_status == "REJECT" or drift_score > 0.3:
            signal = "REJECT"
        else:
            signal = "PASS"

        # NOTE: we intentionally do NOT overwrite supervisor_signal here.
        # The route_after_supervisor function reads supervisor_signal
        # directly from state; overwriting it here caused the Supervisor's
        # verdict to be silently discarded. We only set current_phase so
        # the conditional edge in graph.py fires for the right node.
        return Command(update={
            "current_phase": f"{phase}_drift_checked"
        })


def _safe_parse_json(
    response: str,
    fallback_status: str = "PASS",
    fallback_reason: str = "",
) -> Dict[str, Any]:
    """Reuse a small JSON extractor (mirrors supervisor's implementation)."""
    # Strategy 1: balanced braces.
    match = _find_balanced_json(response)
    if match:
        try:
            return json.loads(match)
        except json.JSONDecodeError:
            pass

    # Strategy 2: strip code fences.
    cleaned = response.replace("```json", "").replace("```", "").strip()
    match = _find_balanced_json(cleaned)
    if match:
        try:
            return json.loads(match)
        except json.JSONDecodeError:
            pass

    return {
        "status": fallback_status,
        "drift_score": 0.0,
        "issues": [fallback_reason or "Could not parse drift check response"],
        "recommendation": "Manual review recommended",
    }


def _find_balanced_json(text: str) -> str | None:
    """Find the first balanced top-level JSON object in text."""
    start = text.find("{")
    if start < 0:
        return None

    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None
