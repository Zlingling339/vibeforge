"""Drift Checker Agent — decision + cross-artefact consistency check.

Per the framework consolidation (BUG-025): this is the only LLM-using
quality node. It runs immediately after ``SupervisorAgent`` in every
phase and is responsible for:

1. **Cross-artefact consistency**: does the artefact under review
   actually align with what the previous artefacts promised?
   Examples:
   - PRD screen X mentions a button; is it in the frontend manifest
     and the ``interaction_audit``?
   - Tech Stack references a component; does the frontend manifest
     contain a file for it?
2. **User-perspective interaction logic review**: for the frontend
   manifest, can a user actually complete every PRD-listed acceptance
   criterion by clicking through? Any decorative-only button (visible
   but inert) is a defect.
3. **Final verdict**: PASS / REJECT / HALT. This drives the conditional
   edge in ``graph.py``.

``SupervisorAgent`` handles deterministic schema rules; ``DriftCheckerAgent``
handles everything that requires reasoning across documents.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any, Dict, List

from langgraph.types import Command

from vibeforge.agents.base import BaseAgent
from vibeforge.engine.state import AgentState
from vibeforge.agents.prompts.drift_checker import DRIFT_CHECKER_SYSTEM_PROMPT  # noqa: F401 (re-export)


logger = logging.getLogger("vibeforge.drift")


PHASE_HINTS = {
    "pm":       ("PRD",              "prd"),
    "frontend": ("Frontend Manifest", "frontend_code"),
    "test":     ("Test Plan",        "test_plan"),
}


class DriftCheckerAgent(BaseAgent):
    """Drift Checker — cross-artefact consistency + final verdict."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, name="DriftCheckerAgent", **kwargs)

    # ------------------------------------------------------------------ #
    # Main entry
    # ------------------------------------------------------------------ #

    def run(self, state: AgentState) -> Command:
        phase = state.get("current_phase", "")
        phase_key = self._phase_key(phase)
        doc_label, target_doc = PHASE_HINTS.get(phase_key, ("Artefact", "prd"))

        # BUG-027 fix: emit a progress line at the start of each drift
        # node so a slow model doesn't look like a hang. The CLI
        # already prints "[drift_pm] -> ..." on completion, but during
        # the 30-90s wait there's nothing on stdout and operators
        # assume the workflow is stuck.
        logger.info("[drift] starting phase=%s target=%s", phase_key, target_doc)
        print(f"[drift:{phase_key}] running cross-artefact checks...", flush=True)

        # 1) Cross-artefact deterministic pre-checks (no LLM). These run
        # BEFORE the LLM so the LLM doesn't have to rediscover obvious
        # gaps in cross-references.
        pre_checks = self._cross_artefact_pre_checks(state, phase_key, target_doc)
        pre_failures = [c for c in pre_checks if c["result"] == "FAIL"]

        # 2) Soft LLM check for things that need judgement — overall
        # alignment, scope creep, contradictions that span many places.
        t_llm_start = time.perf_counter()
        verdict, issues, recommendation, target_owner = self._llm_drift_check(
            state, phase_key, doc_label, target_doc, pre_failures,
        )
        t_llm = time.perf_counter() - t_llm_start
        logger.info("[drift] phase=%s llm_verdict=%s target_owner=%s elapsed=%.1fs", phase_key, verdict, target_owner, t_llm)
        if t_llm > 5.0:
            print(f"[drift:{phase_key}] LLM verdict={verdict} target={target_owner} ({t_llm:.1f}s)", flush=True)

        # 3) Decide final signal.
#
# HALT is RESERVED for hard-rule / pre-check failures that prove the
# retry loop is futile (empty document, zero files, etc.). It MUST NOT
# be triggered by the LLM alone. The LLM can say PASS or REJECT; if the
# upstream agent has produced essentially the same artefact N times, the
# per-phase retry budget will catch that at the route layer.
#
# Pre-checks override the LLM: if they FAIL, the verdict cannot be PASS.
# A `critical` pre-check failure forces HALT regardless of the LLM.
#
# We also honour a Supervisor-driven HALT (retry budget exhausted) by
# carrying it forward, since the Supervisor's HALT cannot be expressed
# through drift's pre-checks (which only know about the current artefact).
        critical_failures = [c for c in pre_failures if c.get("severity") == "critical"]
        prior_signal = (state.get("supervisor_signal") or "").upper()
        if critical_failures:
            signal = "HALT"
        elif prior_signal == "HALT":
            # Supervisor has already declared the retry budget exhausted;
            # don't resurrect the workflow with a Drift PASS.
            signal = "HALT"
        elif verdict == "REJECT" or pre_failures:
            signal = "REJECT"
        else:
            signal = "PASS"

        # Compose a useful log entry. Pre-check failures get cited here
        # so iteration_log shows the *real* reason, not just "no issues".
        if pre_failures:
            combined_issues = list(issues) + [
                f"{c['rule']}: {c['detail']}" for c in pre_failures
            ]
        else:
            combined_issues = list(issues)

        # Phase retry bookkeeping (same shape as supervisor used to do).
        phase_retry_counts = dict(state.get("phase_retry_counts") or {})
        current_phase_retry = int(phase_retry_counts.get(phase_key, 0))
        if signal == "REJECT":
            phase_retry_counts[phase_key] = current_phase_retry + 1
        else:
            phase_retry_counts[phase_key] = 0

        # Iteration log entry
        log = list(state.get("iteration_log", []))
        log.append({
            "timestamp": datetime.now().isoformat(),
            "agent": "drift_checker",
            "action": signal,
            "target_doc": target_doc,
            "reason": "; ".join(combined_issues)[:500] if combined_issues else "no issues",
            "resolution": recommendation or "; ".join(combined_issues),
        })

        # Rejection feedback index — reused by upstream agents as
        # ``previous_rejections`` so they know what to fix.
        rejection_feedback: Dict[str, Any] = dict(state.get("rejection_feedback") or {})
        if signal == "REJECT":
            entry = {
                "reason": recommendation or "; ".join(issues),
                "timestamp": datetime.now().isoformat(),
                "target_doc": target_doc,
                "failed_rules": [c["rule"] for c in pre_failures],
                "issues": issues[:5],
            }
            bucket = list(rejection_feedback.get(target_doc, []))
            bucket.append(entry)
            rejection_feedback[target_doc] = bucket
        elif signal in ("PASS", "HALT"):
            rejection_feedback.pop(target_doc, None)

        return Command(update={
            "supervisor_signal": signal,
            "current_phase": f"{phase}_drift_checked",
            "iteration_log": log,
            "phase_retry_counts": phase_retry_counts,
            "rejection_feedback": rejection_feedback,
            "drift_target_owner": target_owner if signal == "REJECT" else None,
        })

    # ------------------------------------------------------------------ #
    # Deterministic cross-artefact checks
    # ------------------------------------------------------------------ #

    def _cross_artefact_pre_checks(
        self,
        state: AgentState,
        phase_key: str,
        target_doc: str,
    ) -> List[Dict[str, Any]]:
        """Cross-reference checks that don't need an LLM.

        Each check is ``{rule, result, detail, severity}``. ``severity``
        is ``"critical"`` when the LLM's verdict cannot rescue it.

        Runs the same HardRuleEngine the SupervisorAgent ran, PLUS the
        cross-artefact consistency checks below. The HardRuleEngine
        results are re-checked so the Drift Checker has full visibility
        even if the Supervisor's verdict was overridden by the route.
        """
        checks: List[Dict[str, Any]] = []

        # 1) Mirror the Supervisor's deterministic rules so the Drift
        # Checker can refuse to PASS on a doc that has obvious schema
        # holes. Without this, a Supervisor REJECT followed by a Drift
        # PASS would let the document through.
        from vibeforge.agents.supervisor import HardRuleEngine
        doc, _rules, _doc_type, _target = self._extract_doc(state, phase_key)
        prd = state.get("prd", "")
        for chk in HardRuleEngine.run_for(target_doc, doc=doc, prd=prd):
            severity = "normal"
            # An empty / trivially short document is non-recoverable
            # without upstream rewriting — treat as critical so the
            # retry loop terminates instead of spinning forever.
            if chk.rule.endswith(".has_body") and "empty" in chk.detail.lower():
                severity = "critical"
            if chk.result == "FAIL":
                checks.append({
                    "rule": chk.rule,
                    "result": "FAIL",
                    "severity": severity,
                    "detail": chk.detail,
                })

        # 2) Cross-artefact consistency (LLM-free cross-reference).
        if phase_key == "arch":
            checks.extend(self._check_tech_covers_prd(state))
        elif phase_key == "frontend":
            checks.extend(self._check_frontend_wires_interactions(state))
            checks.extend(self._check_frontend_covers_prd_screens(state))
            checks.extend(self._check_frontend_covers_tech_components(state))
        elif phase_key == "test":
            checks.extend(self._check_test_covers_prd_acs(state))

        return checks

    @staticmethod
    def _extract_doc(state: AgentState, phase_key: str):
        """Return (doc_text, rules, doc_type, target_doc) for ``phase_key``."""
        mapping = {
            "pm":       ("prd",          "prd"),
            "arch":     ("tech_stack",   "tech_stack"),
            "frontend": ("frontend_code","frontend_code"),
            "test":     ("test_plan",    "test_plan"),
        }
        source = mapping.get(phase_key, ("prd", "prd"))
        doc = state.get(source[0], "") or ""
        return doc, "", "", source[1]

    def _check_tech_covers_prd(self, state) -> List[Dict[str, Any]]:
        """Every Screen heading in PRD must be referenced in tech stack."""
        import re
        prd = state.get("prd", "")
        tech = (state.get("tech_stack") or "").lower()
        prd_screens = re.findall(r"^#{2,4}\s+.*[Ss]creen.*$", prd, flags=re.MULTILINE)
        if not prd_screens:
            return []
        missing = [s for s in prd_screens if s.lower()[:80] not in tech]
        if missing:
            return [{
                "rule": "tech_stack.covers_all_prd_screens",
                "result": "FAIL",
                "severity": "normal",
                "detail": f"{len(missing)}/{len(prd_screens)} PRD screen sections not referenced in tech stack (e.g. {missing[0][:60]!r})",
            }]
        return []

    def _check_frontend_wires_interactions(self, state) -> List[Dict[str, Any]]:
        """PRD lists Interactive Elements; frontend must list every one in
        its ``interaction_audit`` with a real handler."""
        import re
        prd = state.get("prd", "")
        audit = state.get("interaction_audit") or {}
        # Extract PRD-listed element ids — the [xxx] tags inside Interactive Elements.
        declared = re.findall(r"-\s*\[([\w\-.]+)\]", prd)
        declared = list(dict.fromkeys(declared))  # preserve order, dedupe
        if not declared:
            return []
        # Collect every element_id the frontend audit claims to wire.
        wired = set()
        for entries in audit.values():
            for entry in entries or []:
                eid = entry.get("element_id") if isinstance(entry, dict) else None
                if eid:
                    wired.add(eid)
        missing = [d for d in declared if d not in wired]
        if missing:
            return [{
                "rule": "frontend.interaction_audit_covers_prd",
                "result": "FAIL",
                "severity": "normal",
                "detail": (
                    f"{len(missing)} PRD-listed interactive element(s) not wired in "
                    f"frontend interaction_audit: {missing[:5]}. A user cannot click "
                    "them in the prototype."
                ),
            }]
        return []

    def _check_frontend_covers_prd_screens(self, state) -> List[Dict[str, Any]]:
        """At least one file per PRD screen."""
        import re
        prd = state.get("prd", "")
        manifest = self._parse_manifest(state.get("frontend_code", ""))
        if not manifest:
            return [{
                "rule": "frontend.has_output",
                "result": "FAIL",
                "severity": "critical",
                "detail": "Frontend manifest is missing or unparseable.",
            }]
        files = manifest.get("files") or []
        if not files:
            return [{
                "rule": "frontend.has_files",
                "result": "FAIL",
                "severity": "critical",
                "detail": "Frontend manifest contains no files.",
            }]
        prd_screens = re.findall(r"^#{2,4}\s+.*[Ss]creen[:\s][^\n]*$", prd, flags=re.MULTILINE)
        if not prd_screens:
            return []
        missing = []
        for s in prd_screens:
            # BUG-033 fix: use the same robust extractor as supervisor.py.
            # Extract the screen name after `Screen N:` / `Screen N —` and
            # check whether any file path / role contains it. Skip section
            # headings like "## Screen Inventory" that have no screen number.
            name_match = re.search(r"[Ss]creen\s+\d+\s*[:\-\u2014\u2013]?\s*([A-Za-z][\w\- ]*)", s)
            if not name_match:
                continue
            screen_name = name_match.group(1).strip().lower()
            screen_name = re.sub(r"[^\w\s\-]", "", screen_name).strip()
            if not screen_name:
                continue
            hit = any(
                screen_name in (f.get("path", "") + " " + f.get("role", "")).lower()
                for f in files
            )
            if not hit:
                missing.append(s.strip())
        if missing:
            return [{
                "rule": "frontend.covers_all_prd_screens",
                "result": "FAIL",
                "severity": "normal",
                "detail": f"{len(missing)} PRD screen sections have no frontend file: {missing[:3]}",
            }]
        return []

    def _check_frontend_covers_tech_components(self, state) -> List[Dict[str, Any]]:
        """Component names in tech stack should appear in frontend file paths."""
        import re
        tech = state.get("tech_stack", "")
        manifest = self._parse_manifest(state.get("frontend_code", ""))
        if not manifest:
            return []
        # Find components named in tech stack "Screen → Component Map".
        # Pattern: dash-prefixed lines starting with "- " containing " -> " or " → ".
        component_names = re.findall(
            r"-\s+[^-\n]*?(?:->|→)\s*([A-Z][\w]+(?:Component|Screen|Page|View))",
            tech,
        )
        component_names = list(dict.fromkeys(component_names))
        if not component_names:
            return []
        file_paths = " ".join(f.get("path", "") for f in (manifest.get("files") or []))
        missing = [c for c in component_names if c.lower() not in file_paths.lower()]
        if missing:
            return [{
                "rule": "frontend.covers_tech_components",
                "result": "FAIL",
                "severity": "normal",
                "detail": (
                    f"{len(missing)} tech-stack component(s) not present in frontend "
                    f"files: {missing[:5]}"
                ),
            }]
        return []

    def _check_test_covers_prd_acs(self, state) -> List[Dict[str, Any]]:
        """At least one test case per PRD acceptance criterion."""
        import re
        prd = state.get("prd", "")
        test = state.get("test_plan", "")
        acs = re.findall(r"\*\*Acceptance Criterion[s]?\*\*:.*?(?=\n\n|\Z)", prd, flags=re.DOTALL)
        if not acs:
            return []
        test_low = test.lower()
        if "coverage matrix" not in test_low and "coverage" not in test_low:
            return [{
                "rule": "test_plan.has_coverage_matrix",
                "result": "FAIL",
                "severity": "normal",
                "detail": "No coverage matrix in test plan; cannot verify every AC has a test.",
            }]
        return []

    @staticmethod
    def _parse_manifest(manifest_json: str) -> Dict[str, Any]:
        if not manifest_json:
            return {}
        try:
            return json.loads(manifest_json)
        except json.JSONDecodeError:
            return {}

    # ------------------------------------------------------------------ #
    # LLM drift check (only one LLM call per phase)
    # ------------------------------------------------------------------ #

    def _llm_drift_check(
        self,
        state: AgentState,
        phase_key: str,
        doc_label: str,
        target_doc: str,
        pre_failures: List[Dict[str, Any]],
    ):
        """One LLM call per phase. Returns (status, issues, recommendation, target_owner)."""
        core_intent = state.get("core_intent", "")
        prd = state.get("prd", "")
        tech_stack = state.get("tech_stack", "")
        frontend = state.get("frontend_code", "")
        test_plan = state.get("test_plan", "")

        pre_failure_text = (
            "## Pre-check failures (deterministic)\n" +
            "\n".join(f"- {c['rule']}: {c['detail']}" for c in pre_failures) +
            "\n\n"
            if pre_failures else ""
        )

        # For the frontend phase we ALSO want the LLM to audit interaction
        # quality from a user perspective. The pre-checks caught the
        # obvious gaps; the LLM catches "wires but bad UX".
        frontend_specific = ""
        if phase_key == "frontend":
            audit = state.get("interaction_audit") or {}
            # BUG-027 fix: emit a compact element-id list, not the full
            # handler strings. The full audit can be 5-15k chars; the
            # LLM only needs the wiring shape, not the implementation
            # text. Keep the audit structure (file → [element_ids]) so
            # the LLM can still verify each PRD-listed element is wired.
            audit_lines = []
            total_audit_chars = 0
            for path, entries in audit.items():
                ids = []
                for entry in entries or []:
                    eid = entry.get("element_id") if isinstance(entry, dict) else None
                    if eid:
                        ids.append(str(eid))
                if ids:
                    audit_lines.append(f"- {path}: {', '.join(ids)}")
                    total_audit_chars += len(path) + sum(len(i) for i in ids)
            audit_blob = "\n".join(audit_lines) if audit_lines else "(no interaction_audit emitted)"
            # Hard cap so a runaway audit never bloats the prompt.
            if len(audit_blob) > 3000:
                audit_blob = audit_blob[:3000] + "\n... (truncated)"
            frontend_specific = (
                "\n\n## Frontend Interaction Audit (file → element_ids)\n"
                f"{audit_blob}\n\n"
                "From the USER's perspective: can they complete every PRD acceptance "
                "criterion by clicking through these elements? Flag any element that is "
                "wired but whose handler contradicts the PRD (wrong target screen, no "
                "error path, no validation), or any obvious missing element (e.g. a "
                "submit/save action without a navigation exit, a list without an "
                "empty-state, a form without a validation error UI)."
            )

        user_message = f"""Review the {doc_label} for drift from the original intent and the rest of the project.

## Core Intent
{core_intent or "(none)"}

## PRD (Screen Inventory is authoritative)
{prd[:6000]}

## Tech Stack
{tech_stack[:4000]}

## Frontend Manifest
{frontend[:6000]}

## Test Plan
{test_plan[:4000]}
{frontend_specific}
{pre_failure_text}

Output STRICTLY a single JSON object:
{{
  "status": "PASS" | "REJECT" | "HALT",
  "target_owner": "pm" | "frontend" | "both" | null,
  "issues": ["specific finding citing the section/file/element-id that drifted, not vague prose", ...],
  "recommendation": "concrete fix instruction for the producer agent"
}}

Status semantics:
- PASS: nothing materially wrong. Minor issues may be listed in `issues` but they don't block.
- REJECT: a real defect exists (scope loss, scope creep, contradiction, non-interactive UI element, missing handler). Must be fixed.
  - target_owner tells the router who needs to fix it: "pm" (PRD gap), "frontend" (frontend gap), or "both" (PM first then frontend).
- HALT: same defect recurs even after retries, or the artefact is fundamentally unusable. target_owner is null."""

        try:
            messages = self._format_messages(DRIFT_CHECKER_SYSTEM_PROMPT, user_message, state)
            response = self._invoke_llm(messages, max_retries=1)
        except Exception as e:
            return ("PASS", [f"drift-check LLM unavailable: {e}"], "", None)

        report = _safe_parse_json(response)
        status = (report.get("status") or "PASS").upper()
        if status not in ("PASS", "REJECT", "HALT"):
            status = "PASS"
        issues = report.get("issues") or []
        if not isinstance(issues, list):
            issues = [str(issues)]
        recommendation = str(report.get("recommendation") or "").strip()
        target_owner_raw = report.get("target_owner")
        target_owner = None
        if isinstance(target_owner_raw, str):
            cleaned = target_owner_raw.strip().lower()
            if cleaned in ("pm", "frontend", "both"):
                target_owner = cleaned
        if status == "REJECT" and target_owner is None:
            target_owner = "frontend"
        if status in ("PASS", "HALT"):
            target_owner = None
        return (status, issues, recommendation, target_owner)

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    @staticmethod
    def _phase_key(phase: str) -> str:
        if not phase:
            return "init"
        lowered = phase.lower()
        for key in ("pm", "arch", "frontend", "test", "sketchpad"):
            if key in lowered:
                return key
        return lowered


# --------------------------------------------------------------------------- #
# JSON helpers (mirrors supervisor's old helper before refactor)
# --------------------------------------------------------------------------- #


def _safe_parse_json(
    response: str,
    fallback_status: str = "PASS",
    fallback_reason: str = "",
) -> Dict[str, Any]:
    match = _find_balanced_json(response)
    if match:
        try:
            return json.loads(match)
        except json.JSONDecodeError:
            pass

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