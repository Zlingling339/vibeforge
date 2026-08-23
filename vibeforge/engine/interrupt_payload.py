"""Dual-track interrupt payload (Task 5).

A single interrupt should expose BOTH:
  - ``message``: a human-readable, renderable string (for the CLI / log)
  - ``machine_payload``: a structured dict for programmatic consumers
    (MCP client, subagent driver, automated tests).

Backward compatibility: the outer dict still contains ``type`` and
``state`` fields that older consumers (BUG-018 fix) read. We just add
the new fields next to them.
"""

from typing import Any, Dict, List, Optional


def build_interrupt_payload(
    *,
    interrupt_type: str,
    message: str,
    phase: str,
    state: Dict[str, Any],
    options: Optional[List[Dict[str, Any]]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Return the canonical dual-track payload.

    Fields:
      type            str  — interrupt category (human_confirm_sketch / ...)
      phase           str  — workflow phase label (sketch / req_arch / final)
      message         str  — human-readable text for CLI rendering
      machine_payload dict — structured data for programmatic consumers:
          available_options: [{key, label, description}, ...]
          context:           extra metadata (doc sizes, recent issues, etc.)
          state_snapshot:    full state slice relevant to this decision
          suggested_default: key most users should pick
    """
    options = options or [
        {"key": "yes", "label": "Continue", "description": "Accept and proceed."},
        {"key": "abort", "label": "Abort", "description": "Stop the workflow now."},
        {"key": "feedback", "label": "Refine", "description": "Provide free-form feedback."},
    ]

    machine = {
        "available_options": options,
        "context": context or {},
        "state_snapshot": dict(state),
        "suggested_default": "yes",
    }

    return {
        "type": interrupt_type,
        "phase": phase,
        "message": message,
        "machine_payload": machine,
        # Legacy fields preserved for BUG-018/020 callers (read directly):
        "state": state,
    }
