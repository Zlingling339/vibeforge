"""Supervisor Agent - Quality Supervisor for document verification."""

import json
import re
from datetime import datetime
from typing import Dict, Any, Tuple, Optional

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState


SUPERVISOR_SYSTEM_PROMPT = """You are a Quality Supervisor. Your task is to rigorously verify documents produced by other agents.

Your verification must check:
1. **Completeness**: All required sections present
2. **Correctness**: Information is accurate and makes sense
3. **Consistency**: No contradictions with other documents
4. **Quantifiability**: Acceptance criteria are measurable
5. **Traceability**: Requirements map to implementation
6. **Quality**: Well-structured, professional documentation

Output STRICTLY a single JSON object with this exact structure (no prose):
{
    "status": "PASS" or "REJECT" or "HALT",
    "checks": [
        {
            "rule": "Name of the rule checked",
            "result": "PASS" or "FAIL",
            "detail": "Specific finding"
        }
    ],
    "instruction": "For REJECT: exact fix needed. For HALT: what requires human decision."
}"""


class SupervisorAgent(BaseAgent):
    """Quality Supervisor Agent that validates agent outputs."""

    # Rules for different target documents
    PHASE_RULES: Dict[str, Dict[str, str]] = {
        "prd": {
            "name": "PRD Validation",
            "document_type": "PRD",
            "rules": """
1. Has clear Product Vision section
2. User Stories use "Given... When... Then..." format
3. All acceptance criteria are quantifiable and testable
4. Edge cases are explicitly covered
5. Each AC maps to a specific feature
"""
        },
        "tech_stack": {
            "name": "Tech Stack Validation",
            "document_type": "Tech Stack",
            "rules": """
1. Every component maps to an AC from PRD
2. Data flow is explicit and traceable
3. Code skeletons are complete and runnable
4. Tech stack choices are justified
5. Security considerations are addressed
"""
        },
        "test_plan": {
            "name": "Test Plan Validation",
            "document_type": "Test Plan",
            "rules": """
1. Every acceptance criterion has test coverage
2. Test cases are specific and reproducible
3. Both positive and negative cases included
4. Expected results are explicit
5. Coverage matrix is provided
"""
        },
        "frontend_code": {
            "name": "Frontend Code Validation",
            "document_type": "Frontend Code",
            "rules": """
1. Code matches tech stack specifications
2. Error handling is comprehensive
3. Type safety is implemented
4. Components are complete (not stubs)
5. Follows the specified patterns
6. All PRD acceptance criteria have corresponding code paths
"""
        },
    }

    # Map current_phase -> (target_doc_key, source_field_in_state)
    # BUG-003 fix: frontend now reads frontend_code, NOT tech_stack.
    # Also remember that the agent's *done* suffix must be stripped
    # before matching the phase key (e.g. "frontend_done" -> "frontend").
    PHASE_TO_TARGET: Dict[str, Tuple[str, str]] = {
        "pm": ("prd", "prd"),
        "arch": ("tech_stack", "tech_stack"),
        "frontend": ("frontend_code", "frontend_code"),
        "test": ("test_plan", "test_plan"),
        "sketchpad": ("sketch_content", "sketch_content"),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="SupervisorAgent", **kwargs)

    def run(self, state: AgentState) -> Command:
        """
        Validate document based on current phase.

        Args:
            state: Current workflow state

        Returns:
            Command with supervisor_signal and iteration_log update
        """
        phase = state.get("current_phase", "")

        doc, rules, doc_type, target_doc = self._get_check_context(phase, state)

        user_message = f"""Verify this {doc_type} document against these rules:
{rules}

Document to verify:
{doc}

Respond with ONLY a JSON object."""

        messages = self._format_messages(SUPERVISOR_SYSTEM_PROMPT, user_message, state)
        response = self._invoke_llm(messages)

        # Parse the response (with hardened JSON extraction).
        report = self._safe_parse_json(response)

        # BUG-009/014 fix: increment per-phase retry counter instead of
        # relying on the shared retry_count (which agents kept resetting).
        phase_key = self._phase_key_from_phase(phase)
        phase_retry_counts = dict(state.get("phase_retry_counts") or {})
        current_phase_retry = int(phase_retry_counts.get(phase_key, 0))

        if report["status"] == "REJECT":
            phase_retry_counts[phase_key] = current_phase_retry + 1
        else:
            # PASS or HALT both reset this phase's counter (HALT escalates).
            phase_retry_counts[phase_key] = 0

        # Create iteration log entry
        new_log_entry = {
            "timestamp": datetime.now().isoformat(),
            "agent": "supervisor",
            "action": report["status"],
            "target_doc": target_doc,
            "reason": str(report.get("checks", [])),
            "resolution": report.get("instruction", ""),
        }

        log = list(state.get("iteration_log", []))
        log.append(new_log_entry)

        # BUG-013 fix: surface rejection reasons via a dedicated, indexed
        # dict so agents don't have to re-scan the whole log on each
        # retry. We append the latest instruction keyed by target_doc;
        # readers can grab the full history with ``list(rf.get(td, []))``
        # but typical callers only need the latest reason.
        rejection_feedback: Dict[str, Any] = dict(state.get("rejection_feedback") or {})
        if report["status"] == "REJECT":
            entry = {
                "reason": report.get("instruction", ""),
                "timestamp": datetime.now().isoformat(),
                "target_doc": target_doc,
            }
            bucket = list(rejection_feedback.get(target_doc, []))
            bucket.append(entry)
            rejection_feedback[target_doc] = bucket
        elif report["status"] in ("PASS", "HALT"):
            # Reset the bucket for this target so the next round of
            # regeneration isn't contaminated by stale feedback.
            rejection_feedback.pop(target_doc, None)

        return Command(update={
            "supervisor_signal": report["status"],
            "iteration_log": log,
            "phase_retry_counts": phase_retry_counts,
            "rejection_feedback": rejection_feedback,
            "current_phase": f"{phase}_supervised",
        })

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    def _get_check_context(
        self,
        phase: str,
        state: AgentState,
    ) -> Tuple[str, str, str, str]:
        """Determine which document to check based on phase.

        Returns (document_text, rules_text, document_type, target_doc_key).
        """
        phase_key = self._phase_key_from_phase(phase)
        mapping = self.PHASE_TO_TARGET.get(phase_key)
        if mapping is None:
            # Fallback: treat as PRD review.
            target_doc = "prd"
            doc = state.get("prd", "")
            rules = self.PHASE_RULES["prd"]["rules"]
            doc_type = self.PHASE_RULES["prd"]["document_type"]
            return doc, rules, doc_type, target_doc

        target_doc, source_field = mapping
        doc = state.get(source_field, "")  # type: ignore[arg-type]
        rule_entry = self.PHASE_RULES.get(target_doc, self.PHASE_RULES["prd"])
        return doc, rule_entry["rules"], rule_entry["document_type"], target_doc

    @staticmethod
    def _phase_key_from_phase(phase: str) -> str:
        """Normalise a current_phase value into the routing key.

        Examples:
            'pm_done' -> 'pm'
            'arch_done' -> 'arch'
            'frontend_done' -> 'frontend'
            'frontend_done_supervised' -> 'frontend'
            'init' -> 'init'
        """
        if not phase:
            return "init"
        lowered = phase.lower()
        for key in ("pm", "arch", "frontend", "test", "sketchpad"):
            if key in lowered:
                return key
        return lowered

    def _safe_parse_json(self, response: str) -> Dict[str, Any]:
        """Robustly extract JSON from LLM response.

        LLM responses sometimes include prose around the JSON, which
        means the previous rfind('{')/rfind('}') strategy was unreliable.
        We use a regex to find a balanced top-level JSON object.
        """
        # Strategy 1: scan for a balanced JSON object.
        match = self._find_balanced_json(response)
        if match:
            try:
                return json.loads(match)
            except json.JSONDecodeError:
                pass

        # Strategy 2: strip common code-fence wrappers and retry.
        cleaned = re.sub(r"```(?:json)?", "", response).strip()
        match = self._find_balanced_json(cleaned)
        if match:
            try:
                return json.loads(match)
            except json.JSONDecodeError:
                pass

        # Fallback: HALT to escalate to a human rather than silently PASS.
        return {
            "status": "HALT",
            "checks": [{
                "rule": "parse",
                "result": "FAIL",
                "detail": f"Could not parse supervisor response: {response[:200]}",
            }],
            "instruction": "Supervisor response was malformed. Please review manually.",
        }

    @staticmethod
    def _find_balanced_json(text: str) -> Optional[str]:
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
