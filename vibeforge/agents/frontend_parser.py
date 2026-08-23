"""Parser for Frontend Agent's structured output (Task 4).

The Frontend Agent is asked to emit a JSON manifest of files wrapped in
a single ```json fence, surrounded by optional prose. We extract the
manifest, validate it, and return a normalised dict:
    {"files": [{"path", "content", "language", "role"}], "summary": "..."}

Fallback: if no JSON manifest is found, wrap the entire raw text into a
single "Frontend.md" file so legacy agents / older prompts still work.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional


# Match the FIRST ```json ... ``` block (DOTALL).
_JSON_FENCE_RE = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)


def _coerce_files_field(raw_files: Any) -> Optional[List[Dict[str, Any]]]:
    """Validate that ``files`` is a list of dicts with path+content."""
    if not isinstance(raw_files, list):
        return None
    out: List[Dict[str, Any]] = []
    for entry in raw_files:
        if not isinstance(entry, dict):
            return None
        path = entry.get("path")
        content = entry.get("content")
        if not isinstance(path, str) or not path.strip():
            return None
        if not isinstance(content, str):
            return None
        out.append({
            "path": path.strip(),
            "content": content,
            "language": str(entry.get("language", "")).strip() or _guess_language(path),
            "role": str(entry.get("role", "")).strip(),
        })
    return out if out else None


def _guess_language(path: str) -> str:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return {
        "ts": "typescript",
        "tsx": "tsx",
        "js": "javascript",
        "jsx": "jsx",
        "html": "html",
        "css": "css",
        "scss": "scss",
        "json": "json",
        "md": "markdown",
        "vue": "vue",
        "svelte": "svelte",
    }.get(ext, "")


def _coerce_interaction_audit(raw_audit: Any) -> Dict[str, List[Dict[str, str]]]:
    """Validate the optional ``interaction_audit`` block.

    Schema (best-effort, never raises):
        {
          "<file_path>": [
            {"element_id": "...", "handler": "...", "wired_to_prd_clause": "..."}
          ]
        }
    Returns ``{}`` when the field is missing or malformed — it is
    informational, not required for the prototype to render.
    """
    if not isinstance(raw_audit, dict):
        return {}
    out: Dict[str, List[Dict[str, str]]] = {}
    for file_path, entries in raw_audit.items():
        if not isinstance(file_path, str) or not isinstance(entries, list):
            continue
        cleaned: List[Dict[str, str]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            element_id = str(entry.get("element_id", "")).strip()
            handler = str(entry.get("handler", "")).strip()
            wired = str(entry.get("wired_to_prd_clause", "")).strip()
            if not element_id or not handler:
                continue
            cleaned.append({
                "element_id": element_id,
                "handler": handler,
                "wired_to_prd_clause": wired,
            })
        if cleaned:
            out[file_path] = cleaned
    return out


def _coerce_wiring(raw_wiring: Any) -> List[Dict[str, str]]:
    """Validate the per-file ``wiring`` field.

    Each entry documents one interactive element in the file:
        {"element_id": "...", "handler_ref": "...", "wired_to_prd_clause": "...", "validated": "true"/"false"}

    Returns ``[]`` when the field is missing or malformed. Robustness
    scanning downstream relies on this — never raise.
    """
    if not isinstance(raw_wiring, list):
        return []
    out: List[Dict[str, str]] = []
    for entry in raw_wiring:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("element_id", "")).strip()
        if not eid:
            continue
        out.append({
            "element_id": eid,
            "handler_ref": str(entry.get("handler_ref", "")).strip(),
            "wired_to_prd_clause": str(entry.get("wired_to_prd_clause", "")).strip(),
            "validated": "true" if str(entry.get("validated", "")).lower() in ("true", "1", "yes") else "false",
        })
    return out


def _coerce_error_paths(raw_paths: Any) -> List[str]:
    """Validate the per-file ``error_path`` field — list of failure handling
    labels this file implements (e.g. "empty-cart-display").
    """
    if not isinstance(raw_paths, list):
        return []
    return [str(p).strip() for p in raw_paths if str(p).strip()]


def _coerce_robust_audit(raw_audit: Any) -> Dict[str, Dict[str, List[str]]]:
    """Validate the optional ``interaction_audit_robust`` block.

    Schema (best-effort):
        {
          "<file_path>": {
            "wired": ["add-btn", "search-input"],
            "decorative": ["logo-img"],
            "missing": ["back-btn"]
          }
        }
    """
    if not isinstance(raw_audit, dict):
        return {}
    out: Dict[str, Dict[str, List[str]]] = {}
    for file_path, buckets in raw_audit.items():
        if not isinstance(file_path, str) or not isinstance(buckets, dict):
            continue
        wired = [str(x).strip() for x in (buckets.get("wired") or []) if str(x).strip()]
        decorative = [str(x).strip() for x in (buckets.get("decorative") or []) if str(x).strip()]
        missing = [str(x).strip() for x in (buckets.get("missing") or []) if str(x).strip()]
        out[file_path] = {"wired": wired, "decorative": decorative, "missing": missing}
    return out


def parse_frontend_output(raw: str) -> Dict[str, Any]:
    """
    Return a normalised manifest:
        {
          "files": [...],
          "summary": "...",
          "screens": [...],
          "interaction_audit": {...},
          "interaction_audit_robust": {...}
        }

    Looks for a ```json ... ``` fence first. If not found, falls back to
    wrapping the raw output as a single Markdown file. The audit blocks
    are preserved when present so downstream quality gates can verify
    every PRD-listed element is wired and the file has explicit error
    paths.

    BUG-035 fix: the legacy "wrap prose as a single Frontend.md file"
    fallback hid refusals such as "I cannot generate code without tools"
    by stuffing the prose into ``files[0].content``. Downstream gates
    then saw ``frontend_file_count >= 1`` and treated it as a delivered
    manifest. We now return ``files=[]`` when the only "file" we'd emit
    is the legacy markdown wrapper AND the raw text matches refusal
    heuristics, so the caller's output_validator can reject the output
    and retry with the next fallback LLM.
    """
    if not raw or not raw.strip():
        return {
            "files": [], "summary": "", "screens": [],
            "interaction_audit": {}, "interaction_audit_robust": {},
        }

    m = _JSON_FENCE_RE.search(raw)
    if m:
        try:
            payload = json.loads(m.group(1))
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            files = _coerce_files_field(payload.get("files"))
            if files is not None:
                # BUG-028: merge per-file wiring/error_path onto each file
                # entry so drift-check and tester can audit robustness
                # without re-parsing the raw output.
                raw_files = payload.get("files") or []
                wiring_by_path: Dict[str, List[Dict[str, str]]] = {}
                errors_by_path: Dict[str, List[str]] = {}
                for entry in raw_files:
                    if not isinstance(entry, dict):
                        continue
                    p = str(entry.get("path", "")).strip()
                    if not p:
                        continue
                    w = _coerce_wiring(entry.get("wiring"))
                    if w:
                        wiring_by_path[p] = w
                    e = _coerce_error_paths(entry.get("error_path"))
                    if e:
                        errors_by_path[p] = e
                for f in files:
                    p = f["path"]
                    if p in wiring_by_path:
                        f["wiring"] = wiring_by_path[p]
                    if p in errors_by_path:
                        f["error_path"] = errors_by_path[p]

                summary = str(payload.get("summary", "")).strip()
                audit = _coerce_interaction_audit(payload.get("interaction_audit"))
                robust_audit = _coerce_robust_audit(payload.get("interaction_audit_robust"))
                # If the model wrote prose around the manifest, capture it.
                prose_above = raw[:m.start()].strip()
                prose_below = raw[m.end():].strip()
                combined_prose = "\n\n".join(
                    p for p in (prose_above, prose_below) if p
                )
                return {
                    "files": files,
                    "summary": summary or combined_prose,
                    "interaction_audit": audit,
                    "interaction_audit_robust": robust_audit,
                    "screens": payload.get("screens") or [],
                }

    # Fallback: legacy single-string output. BUG-035: when the prose
    # smells like a refusal ("I cannot generate code without tools"),
    # surface it as an empty manifest so downstream callers can detect
    # the refusal and fall back to the next LLM rather than writing the
    # prose into a Frontend.md file and pretending it's a real artefact.
    if _looks_like_refusal(raw):
        return {
            "files": [], "summary": raw.strip(),
            "screens": [],
            "interaction_audit": {}, "interaction_audit_robust": {},
        }
    return {
        "files": [{
            "path": "Frontend.md",
            "content": raw,
            "language": "markdown",
            "role": "single-document",
        }],
        "summary": "",
        "screens": [],
        "interaction_audit": {},
        "interaction_audit_robust": {},
    }


# Refusal-detection keywords. Mirrors ``vibeforge.agents.frontend._looks_like_refusal``
# -- duplicated here to avoid an import cycle (frontend.py imports this
# module). Keep the two in sync.
_REFUSAL_HINTS = (
    "无法", "不能", "工具", "文件系统", "workspace", "shell", "调用",
    "无法生成", "cannot", "unable", "no tools", "no file system",
    "tool", "read or modify",
)


def _looks_like_refusal(text: str) -> bool:
    if not text:
        return False
    lowered = text.lower()
    return any(h in lowered for h in _REFUSAL_HINTS)


def render_manifest(manifest: Dict[str, Any]) -> str:
    """Serialise a parsed manifest back to JSON (for in-memory state)."""
    return json.dumps(manifest, ensure_ascii=False, indent=2)


def manifest_summary(manifest: Dict[str, Any]) -> str:
    """One-line human-readable summary: 'N files: a.html, b.tsx, …'."""
    files = manifest.get("files") or []
    if not files:
        return "(no files)"
    names = [f["path"] for f in files[:6]]
    suffix = f" (+{len(files) - 6} more)" if len(files) > 6 else ""
    return f"{len(files)} files: {', '.join(names)}{suffix}"