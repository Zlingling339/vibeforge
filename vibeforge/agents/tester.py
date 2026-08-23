"""Tester Agent - Performs adversarial review of frontend code against PRD.

The prompt string lives in ``vibeforge/agents/prompts/tester.py``.
"""

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import as_text
from vibeforge.agents.pm import _collect_rejections, _build_user_message, _consume_human_feedback
from vibeforge.agents.prompts.tester import TESTER_SYSTEM_PROMPT  # noqa: F401 (re-export)


class TesterAgent(BaseAgent):
    """Tester Agent: 对抗式审查 frontend + PRD。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="TesterAgent", **kwargs)

    def run(self, state: AgentState) -> Command:
        prd = state.get("prd", "")
        frontend_code = state.get("frontend_code", "")
        frontend_audit = state.get("interaction_audit_robust", {}) or {}
        frontend_audit_simple = state.get("interaction_audit", {}) or {}
        human_feedback = state.get("human_feedback", "")

        previous_rejections = _collect_rejections(state, "test_plan")

        preamble = f"""Perform adversarial review of frontend code against PRD.

## PRD
{prd}

## Frontend Manifest
{frontend_code}

## Frontend interaction_audit_robust
{frontend_audit}

## Frontend interaction_audit (legacy)
{frontend_audit_simple}

OUTPUT FORMAT (strict markdown):
- Part A: Findings table (id, category, location, PRD ref, description)
- Part B: Coverage Matrix + per-screen E2E walk-through
- Part C: Verdict with target_owner (pm/frontend/both/null)
- Part D: Concrete fix instructions"""

        user_message = _build_user_message(preamble, previous_rejections, human_feedback)

        messages = self._format_messages(TESTER_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        raw_text = as_text(response, field="test_plan")

        # Parse Part C verdict so we can drive the conditional edge.
        verdict, target_owner = _parse_tester_verdict(raw_text)

        # Phase retry bookkeeping
        phase_retry_counts = dict(state.get("phase_retry_counts") or {})
        current_phase_retry = int(phase_retry_counts.get("test", 0))
        if verdict == "REJECT":
            phase_retry_counts["test"] = current_phase_retry + 1
        else:
            phase_retry_counts["test"] = 0

        # Iteration log
        from datetime import datetime
        log = list(state.get("iteration_log", []))
        log.append({
            "timestamp": datetime.now().isoformat(),
            "agent": "tester",
            "action": verdict,
            "target_doc": "test_plan",
            "reason": f"target_owner={target_owner}; findings extracted from Part A",
            "resolution": f"{verdict} -> {target_owner or 'END'}",
        })

        # Rejection feedback
        rejection_feedback: dict = dict(state.get("rejection_feedback") or {})
        if verdict == "REJECT":
            bucket = list(rejection_feedback.get("test_plan", []))
            bucket.append({
                "timestamp": datetime.now().isoformat(),
                "target_doc": "test_plan",
                "reason": f"target_owner={target_owner}",
                "issues": [f"Part A findings: see test_plan"],
            })
            rejection_feedback["test_plan"] = bucket
        elif verdict in ("PASS", "HALT"):
            rejection_feedback.pop("test_plan", None)

        _, clear_cmd = _consume_human_feedback(state)
        merged = {
            **clear_cmd.update,
            "test_plan": raw_text,
            "supervisor_signal": verdict,
            "current_phase": "test_done",
            "phase_retry_counts": phase_retry_counts,
            "iteration_log": log,
            "rejection_feedback": rejection_feedback,
            "drift_target_owner": target_owner if verdict == "REJECT" else None,
        }
        return Command(update=merged)


def _parse_tester_verdict(text: str) -> tuple[str, str | None]:
    """Extract the Part C verdict (PASS/REJECT/HALT) and target_owner from tester output."""
    import re

    status_match = re.search(
        r'\*\*Status\*\*:\s*(PASS|REJECT|HALT)',
        text,
        re.IGNORECASE,
    )
    owner_match = re.search(
        r'\*\*target_owner\*\*:\s*(pm|frontend|both|null)',
        text,
        re.IGNORECASE,
    )

    status = (status_match.group(1).upper() if status_match else "PASS")
    raw_owner = (owner_match.group(1).strip().lower() if owner_match else None)
    target_owner: str | None = None
    if isinstance(raw_owner, str) and raw_owner not in ("null", "none", ""):
        target_owner = raw_owner

    # If REJECT but no target_owner, default to "frontend"
    if status == "REJECT" and target_owner is None:
        target_owner = "frontend"

    return status, target_owner