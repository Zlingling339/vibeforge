"""Supervisor Agent - Deterministic quality gate for all artefacts.

v3 (BUG-025 consolidation): this node runs ONLY hard-schema checks
(no LLM). The LLM-powered qualitative review lives exclusively in
``DriftCheckerAgent``. The supervisor's job is to cheaply reject
documents that are trivially broken (missing sections, empty body,
wrong schema) before they reach the expensive LLM call downstream.

Each invocation sets ``supervisor_signal`` (PASS / REJECT / HALT)
which drives the conditional edges in ``graph.py``. Retry budget
enforcement is also here so that hard-rule failures that survive
max_retries are escalated to HALT immediately.
"""

import json
import logging
import re
from datetime import datetime
from typing import Dict, Any, Tuple, Optional, List

logger = logging.getLogger("vibeforge.supervisor")

from langgraph.types import Command
from pydantic import BaseModel, Field, ValidationError

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState


# --------------------------------------------------------------------------- #
# Hard schema (Task 7) — pydantic models that frame what "valid" means.
# --------------------------------------------------------------------------- #


class CheckResult(BaseModel):
    rule: str
    result: str  # "PASS" | "FAIL"
    detail: str = ""
    source: str = "hard"  # "hard" | "llm"


class SupervisorReport(BaseModel):
    """The canonical supervisor verdict. Always has these fields, regardless
    of whether the LLM produced them or the hard engine did."""
    status: str = Field(..., pattern=r"^(PASS|REJECT|HALT)$")
    checks: List[CheckResult] = Field(default_factory=list)
    instruction: str = ""
    llm_review: str = ""  # soft, never affects status

    @property
    def failed_rules(self) -> List[CheckResult]:
        return [c for c in self.checks if c.result == "FAIL"]


# --------------------------------------------------------------------------- #
# HardRuleEngine — pure functions, easy to unit test
# --------------------------------------------------------------------------- #


class HardRuleEngine:
    """Deterministic checks against the artefact. LLM is never consulted."""

    @staticmethod
    def check_prd(text: str) -> List[CheckResult]:
        out: List[CheckResult] = []
        if not text or len(text.strip()) < 200:
            out.append(CheckResult(rule="prd.has_body", result="FAIL",
                                   detail=f"PRD is empty or too short ({len(text or '')} chars)"))
        if "## " not in text and "# " not in text:
            out.append(CheckResult(rule="prd.has_sections", result="FAIL",
                                   detail="No markdown headings found"))
        if "Screen" not in text and "screen" not in text:
            out.append(CheckResult(rule="prd.has_screen_inventory", result="FAIL",
                                   detail='No "Screen" mention — Screen / Interaction Inventory may be missing'))
        # Try to find at least one user story in Given/When/Then form.
        if not re.search(r"\b[Gg]iven\b.*\b[Ww]hen\b.*\b[Tt]hen\b", text, flags=re.DOTALL):
            out.append(CheckResult(rule="prd.has_gwt_stories", result="FAIL",
                                   detail="No Given/When/Then user story found"))

        # BUG-025 fix: every Screen section must enumerate its
        # Interactive Elements. Without this downstream agents ship
        # decorative-only buttons.
        screen_blocks = re.findall(
            r"^#{2,4}\s+.*[Ss]creen.*?(?=^#{2,4}\s|\Z)",
            text or "",
            flags=re.MULTILINE | re.DOTALL,
        )
        if screen_blocks:
            missing = []
            for blk in screen_blocks:
                if "Interactive Elements" not in blk:
                    # Extract a short label (first non-heading line) for the error.
                    first_line = next(
                        (ln.strip() for ln in blk.splitlines() if ln.strip() and not ln.lstrip().startswith("#")),
                        blk[:60],
                    )
                    missing.append(first_line[:60])
            if missing:
                out.append(CheckResult(
                    rule="prd.screens_have_interaction_manifest",
                    result="FAIL",
                    detail=(
                        f"{len(missing)} screen section(s) lack an 'Interactive Elements' "
                        f"block: {missing[:3]}"
                    ),
                ))
        return out

    @staticmethod
    def check_tech_stack(text: str, prd: str = "") -> List[CheckResult]:
        out: List[CheckResult] = []
        if not text or len(text.strip()) < 200:
            out.append(CheckResult(rule="tech_stack.has_body", result="FAIL",
                                   detail=f"Tech Stack is empty or too short ({len(text or '')} chars)"))
        # Heuristic: must mention 'Component' or 'Map' to qualify as having the Screen → Component Map.
        if "Component" not in text and "component" not in text:
            out.append(CheckResult(rule="tech_stack.has_component_map", result="FAIL",
                                   detail='No "Component" mention — Screen → Component Map may be missing'))
        # Cross-check: every Screen heading in PRD should appear in tech stack.
        prd_screens = re.findall(r"^#{2,4}\s+.*[Ss]creen.*$", prd or "", flags=re.MULTILINE)
        if prd_screens:
            tech_low = (text or "").lower()
            missing = [s for s in prd_screens if s.lower()[:80] not in tech_low]
            if missing:
                out.append(CheckResult(
                    rule="tech_stack.covers_all_prd_screens",
                    result="FAIL",
                    detail=f"{len(missing)}/{len(prd_screens)} PRD screen sections not referenced in tech stack",
                ))
        return out

    @staticmethod
    def check_frontend(manifest_json: str, prd: str = "") -> List[CheckResult]:
        out: List[CheckResult] = []
        if not manifest_json or not manifest_json.strip():
            out.append(CheckResult(rule="frontend.has_output", result="FAIL",
                                   detail="Frontend output is empty"))
            return out
        try:
            data = json.loads(manifest_json)
        except json.JSONDecodeError as e:
            out.append(CheckResult(rule="frontend.manifest_valid_json", result="FAIL",
                                   detail=f"Frontend manifest is not valid JSON: {e}"))
            return out
        files = data.get("files") if isinstance(data, dict) else None
        if not isinstance(files, list) or not files:
            out.append(CheckResult(rule="frontend.has_files", result="FAIL",
                                   detail="Frontend manifest contains no files"))
            return out
        # Every file must have path + content.
        bad = [f for f in files if not f.get("path") or not isinstance(f.get("content"), str)]
        if bad:
            out.append(CheckResult(rule="frontend.files_complete", result="FAIL",
                                   detail=f"{len(bad)} files missing path/content"))
        # Cross-check: every PRD screen must have at least one file referencing it.
        prd_screens = re.findall(r"^#{2,4}\s+.*[Ss]creen[:\s][^\n]*$", prd or "", flags=re.MULTILINE)
        if prd_screens:
            # Build screen-name → file mapping from the new `screens[]` top-level field
            # (authoritative) and fall back to path+role string inclusion.
            screen_to_file: Dict[str, str] = {}
            for s_entry in (data.get("screens") or []):
                if isinstance(s_entry, dict):
                    name = str(s_entry.get("name") or "").strip()
                    path = str(s_entry.get("path") or "").strip()
                    if name and path:
                        screen_to_file[name.lower()] = path.lower()

            missing = []
            for s in prd_screens:
                name_match = re.search(r"[Ss]creen\s+\d+\s*[:\-\u2014\u2013]?\s*([A-Za-z][\w\- ]*)", s)
                if not name_match:
                    continue
                screen_name = name_match.group(1).strip().lower()
                screen_name = re.sub(r"[^\w\s\-]", "", screen_name).strip()
                if not screen_name:
                    continue
                # Primary: check screens[] direct mapping
                if screen_name in screen_to_file:
                    continue  # covered
                # Fallback: check path + role string inclusion
                hit = any(
                    screen_name in (f.get("path", "") + " " + f.get("role", "")).lower()
                    for f in files
                )
                if not hit:
                    missing.append(s.strip())
            if missing:
                out.append(CheckResult(
                    rule="frontend.covers_all_prd_screens",
                    result="FAIL",
                    detail=f"{len(missing)}/{len(prd_screens)} PRD screen sections not covered by frontend files",
                ))
        return out

    @staticmethod
    def check_test_plan(text: str, prd: str = "") -> List[CheckResult]:
        out: List[CheckResult] = []
        if not text or len(text.strip()) < 200:
            out.append(CheckResult(rule="test_plan.has_body", result="FAIL",
                                   detail=f"Test Plan is empty or too short ({len(text or '')} chars)"))
        if "Coverage" not in text and "coverage" not in text and "matrix" not in text.lower():
            out.append(CheckResult(rule="test_plan.has_coverage_matrix", result="FAIL",
                                   detail='No coverage matrix mentioned'))
        return out

    @staticmethod
    def check_sketch(text: str) -> List[CheckResult]:
        out: List[CheckResult] = []
        if not text or len(text.strip()) < 50:
            out.append(CheckResult(rule="sketch.has_body", result="FAIL",
                                   detail=f"Sketch is empty or too short ({len(text or '')} chars)"))
        return out

    @classmethod
    def run_for(cls, target_doc: str, *, doc: str, prd: str = "") -> List[CheckResult]:
        if target_doc == "prd":
            return cls.check_prd(doc)
        if target_doc == "frontend_code":
            return cls.check_frontend(doc, prd=prd)
        if target_doc == "test_plan":
            return cls.check_test_plan(doc, prd=prd)
        return []

    @staticmethod
    def decide(checks: List[CheckResult], retry_count: int, max_retries: int = 3) -> Tuple[str, str]:
        """Return (status, instruction) from hard-rule output.
        REJECT if any FAIL; HALT if retry budget exhausted; else PASS."""
        failures = [c for c in checks if c.result == "FAIL"]
        if failures:
            detail = "; ".join(f"{c.rule}: {c.detail}" for c in failures[:3])
            if retry_count + 1 >= max_retries:
                return "HALT", f"Hard-rule failures after {retry_count + 1} attempts: {detail}"
            return "REJECT", f"Fix: {detail}"
        return "PASS", ""


# --------------------------------------------------------------------------- #
# SupervisorAgent
# --------------------------------------------------------------------------- #


class SupervisorAgent(BaseAgent):
    """Quality Supervisor — hard schema decides, LLM only annotates."""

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
6. Contains a "Screen / Interaction Inventory" section that enumerates EVERY screen / modal / step the user will encounter, in order, with at least one acceptance criterion attached to each screen. Reject if any user story implies a screen that is not listed.
""",
        },
        "tech_stack": {
            "name": "Tech Stack Validation",
            "document_type": "Tech Stack",
            "rules": "(deprecated — v3 inline in PRD)",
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
""",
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
7. Starts with an "## End-to-End Flow" markdown section listing every screen in order with a one-sentence description each
8. For every screen listed in the PRD's Screen / Interaction Inventory, at least one component file is present. Compare the screen names against the listed screens and FAIL if any are missing.
""",
        },
    }

    PHASE_TO_TARGET: Dict[str, Tuple[str, str]] = {
        "pm": ("prd", "prd"),
        "frontend": ("frontend_code", "frontend_code"),
        "test": ("test_plan", "test_plan"),
    }

    MAX_RETRIES = 3

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="SupervisorAgent", **kwargs)

    def run(self, state: AgentState) -> Command:
        phase = state.get("current_phase", "")

        # BUG-030 fix: if a producer agent LLM-failed and routed here
        # with ``current_phase`` already set to ``llm_unavailable`` /
        # ``..._error``, do NOT write our own ``current_phase`` again —
        # the previous step already produced a write for that channel,
        # and writing it twice in the same step crashes LangGraph with
        # ``InvalidUpdateError``. Short-circuit and let the conditional
        # edge take us to ``memory_final`` via the existing HALT signal.
        if isinstance(phase, str) and ("llm_unavailable" in phase or phase.endswith("_error")):
            return Command(update={
                "supervisor_signal": "HALT",
                "iteration_log": list(state.get("iteration_log") or []),
            })

        doc, rules, doc_type, target_doc = self._get_check_context(phase, state)
        prd = state.get("prd", "")

        # 1) Hard schema (deterministic, no LLM call)
        hard_checks = HardRuleEngine.run_for(target_doc, doc=doc, prd=prd)
        for c in hard_checks:
            c.source = "hard"

        # 2) Decide status (no LLM involvement — LLM evaluation lives in
        # the DriftCheckerAgent, which runs immediately after this node.)
        phase_key = self._phase_key_from_phase(phase)
        phase_retry_counts = dict(state.get("phase_retry_counts") or {})
        current_phase_retry = int(phase_retry_counts.get(phase_key, 0))

        status, instruction = HardRuleEngine.decide(
            hard_checks, current_phase_retry, max_retries=self.MAX_RETRIES,
        )

        # Build the canonical report
        report = SupervisorReport(
            status=status,
            checks=hard_checks,
            instruction=instruction,
            llm_review="",
        )

        # Phase retry bookkeeping
        if status == "REJECT":
            phase_retry_counts[phase_key] = current_phase_retry + 1
        else:
            phase_retry_counts[phase_key] = 0

        # Iteration log
        new_log_entry = {
            "timestamp": datetime.now().isoformat(),
            "agent": "supervisor",
            "action": report.status,
            "target_doc": target_doc,
            "reason": str(report.checks),
            "resolution": report.instruction,
        }
        log = list(state.get("iteration_log", []))
        log.append(new_log_entry)

        # Rejection feedback index
        rejection_feedback: Dict[str, Any] = dict(state.get("rejection_feedback") or {})
        if report.status == "REJECT":
            entry = {
                "reason": report.instruction,
                "timestamp": datetime.now().isoformat(),
                "target_doc": target_doc,
                "failed_rules": [c.rule for c in report.failed_rules],
            }
            bucket = list(rejection_feedback.get(target_doc, []))
            bucket.append(entry)
            rejection_feedback[target_doc] = bucket
        elif report.status in ("PASS", "HALT"):
            rejection_feedback.pop(target_doc, None)

        return Command(update={
            "supervisor_signal": report.status,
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
        phase_key = self._phase_key_from_phase(phase)
        mapping = self.PHASE_TO_TARGET.get(phase_key)
        if mapping is None:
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
        if not phase:
            return "init"
        lowered = phase.lower()
        for key in ("pm", "frontend", "test"):
            if key in lowered:
                return key
        return lowered
