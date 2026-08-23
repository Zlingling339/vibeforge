"""File storage for VibeForge documents.

v2.0 storage layout (under ``output/projects/<name>/``):
    PRD.md
    TechStack.md
    Frontend.md            # now an artifacts manifest (JSON) — see Task 4
    Frontend/<name>.<ext>  # individual frontend files
    TestPlan.md
    IterationLog.md        # human-readable rendering
    Sketch.md              # optional
    FinalPackage.md        # optional
    manifest.json          # machine-readable artifact list (see Task 3)
    project.json           # workflow control state (phase, retries, etc.)
"""

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from vibeforge.engine.state import AgentState


class FileStorage:
    """File storage handler for VibeForge documents (with manifest protocol)."""

    def __init__(self, base_dir: str = "output"):
        self.base_dir = Path(base_dir)

    # ------------------------------------------------------------------ #
    # Sanitize
    # ------------------------------------------------------------------ #

    def _sanitize_name(self, name: str) -> str:
        # Strip traversal attempts first (before path-separator normalisation
        # so that "../etc" is caught even on Unix).
        safe = name.replace("..", "_").replace("/", "_").replace("\\", "_").strip()
        # Truncate AFTER sanitisation so the length cap is accurate.
        return safe[:60] or "unnamed"

    def _safe_filename(self, name: str) -> str:
        """Allow path separators only within the project dir; forbid absolute paths and '..'."""
        # Reject absolute paths and '..' traversals; preserve '/' for relative paths inside project.
        if name.startswith(("/", "\\")) or ".." in Path(name).parts:
            raise ValueError(f"Unsafe artifact path: {name!r}")
        # Normalize Windows backslashes.
        return name.replace("\\", "/")

    # ------------------------------------------------------------------ #
    # Save (timestamped dir)
    # ------------------------------------------------------------------ #

    def save(self, state: AgentState, output_dir: Optional[str] = None) -> Path:
        if output_dir:
            output_path = self.base_dir / output_dir
        else:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = self.base_dir / f"vibeforge_{timestamp}"

        output_path.mkdir(parents=True, exist_ok=True)
        self._persist_all(output_path, state)
        return output_path

    # ------------------------------------------------------------------ #
    # Save (named project dir)
    # ------------------------------------------------------------------ #

    def save_project(
        self,
        state: AgentState,
        project_name: str,
    ) -> Path:
        project_dir = self.base_dir / "projects" / self._sanitize_name(project_name)
        project_dir.mkdir(parents=True, exist_ok=True)
        self._persist_all(project_dir, state)
        return project_dir

    # ------------------------------------------------------------------ #
    # Persistence core
    # ------------------------------------------------------------------ #

    def _persist_all(self, project_dir: Path, state: AgentState) -> None:
        """Write all artifacts + manifest + project.json."""
        artifacts: List[Dict[str, Any]] = []

        # --- Plain Markdown documents ---------------------------------- #
        for label, doc in [
            ("prd", "PRD.md"),
            ("tech_stack", "TechStack.md"),
            ("test_plan", "TestPlan.md"),
        ]:
            content = state.get(label, "") or ""
            self._save_document(project_dir, doc, content)
            if content:
                artifacts.append(self._make_artifact(doc, "markdown", content, label))

        # --- Frontend (v2: JSON manifest of files) --------------------- #
        frontend_artifacts = self._write_frontend_manifest(project_dir, state)
        artifacts.extend(frontend_artifacts)

        # --- Optional docs --------------------------------------------- #
        for label, doc in [("sketch_content", "Sketch.md"), ("final_package", "FinalPackage.md")]:
            content = state.get(label, "") or ""
            if content:
                self._save_document(project_dir, doc, content)
                artifacts.append(self._make_artifact(doc, "markdown", content, label))

        # --- IterationLog (markdown rendering + json sidecar) ----------- #
        log = state.get("iteration_log", []) or []
        self._save_document(project_dir, "IterationLog.md", self._format_log(log))
        self._save_json(project_dir / "iteration_log.json", list(log))

        # --- manifest.json --------------------------------------------- #
        manifest = {
            "schema_version": 1,
            "project_name": state.get("core_intent") or project_dir.name,
            "generated_at": datetime.now().isoformat(),
            "current_phase": state.get("current_phase", ""),
            "supervisor_signal": state.get("supervisor_signal", "PASS"),
            "artifacts": artifacts,
            "artifact_count": len(artifacts),
        }
        self._save_json(project_dir / "manifest.json", manifest)

        # --- project.json (workflow control) --------------------------- #
        self._save_json(project_dir / "project.json", {
            "name": project_dir.name,
            "core_intent": state.get("core_intent", ""),
            "user_query": state.get("user_query", ""),
            "last_modified": datetime.now().isoformat(),
            "current_phase": state.get("current_phase", ""),
            "supervisor_signal": state.get("supervisor_signal", "PASS"),
            "human_feedback": state.get("human_feedback", ""),
            "max_retries": state.get("max_retries"),
            "phase_retry_counts": dict(state.get("phase_retry_counts") or {}),
            "rejection_feedback": dict(state.get("rejection_feedback") or {}),
        })

    # ------------------------------------------------------------------ #
    # Frontend manifest writer (Task 4 paired)
    # ------------------------------------------------------------------ #

    def _write_frontend_manifest(
        self,
        project_dir: Path,
        state: AgentState,
    ) -> List[Dict[str, Any]]:
        """Persist frontend output. Accepts either JSON manifest (preferred)
        or a legacy single string (BUG-002 backward compat).
        Returns the list of artifacts added to the project manifest.
        """
        frontend = state.get("frontend_code", "") or ""
        artifacts: List[Dict[str, Any]] = []

        # Try parsing as JSON manifest first.
        parsed = self._try_parse_frontend_manifest(frontend)
        if parsed is not None:
            frontend_dir = project_dir / "Frontend"
            frontend_dir.mkdir(exist_ok=True)
            for entry in parsed.get("files", []):
                rel = entry.get("path")
                content = entry.get("content", "")
                if not rel:
                    continue
                try:
                    safe_rel = self._safe_filename(rel)
                except ValueError:
                    continue
                out_path = frontend_dir / safe_rel
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(content, encoding="utf-8")
                artifacts.append(self._make_artifact(
                    f"Frontend/{safe_rel}",
                    entry.get("language", "text"),
                    content,
                    "frontend_code",
                    extra={"role": entry.get("role", "")},
                ))
            # Manifest file itself is also an artifact (small).
            manifest_json = json.dumps(parsed, ensure_ascii=False, indent=2)
            (frontend_dir / "manifest.json").write_text(manifest_json, encoding="utf-8")
            artifacts.append(self._make_artifact(
                "Frontend/manifest.json", "json", manifest_json, "frontend_manifest"
            ))
            return artifacts

        # Legacy: frontend_code is a single string. Wrap as one artifact.
        if frontend.strip():
            self._save_document(project_dir, "Frontend.md", frontend)
            artifacts.append(self._make_artifact("Frontend.md", "text", frontend, "frontend_code"))
        return artifacts

    def _try_parse_frontend_manifest(self, raw: str) -> Optional[Dict[str, Any]]:
        """If raw is a JSON manifest {"files": [...]} return it; else None."""
        if not raw or not raw.strip().startswith("{"):
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict) or "files" not in data:
            return None
        if not isinstance(data["files"], list):
            return None
        return data

    def _make_artifact(
        self,
        path: str,
        kind: str,
        content: str,
        source_field: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        h = hashlib.sha256((content or "").encode("utf-8")).hexdigest()[:16]
        a: Dict[str, Any] = {
            "path": path,
            "kind": kind,
            "bytes": len(content or ""),
            "sha256_16": h,
            "source_field": source_field,
        }
        if extra:
            a.update(extra)
        return a

    # ------------------------------------------------------------------ #
    # Load
    # ------------------------------------------------------------------ #

    def load_project(self, project_name: str) -> Optional[AgentState]:
        project_dir = self.base_dir / "projects" / self._sanitize_name(project_name)

        if not project_dir.exists():
            return None

        state: AgentState = {
            "prd": self._read_file(project_dir / "PRD.md") or "",
            "tech_stack": self._read_file(project_dir / "TechStack.md") or "",
            "frontend_code": self._read_frontend_legacy_or_manifest(project_dir),
            "test_plan": self._read_file(project_dir / "TestPlan.md") or "",
            "iteration_log": self._parse_log(project_dir),
            "sketch_content": self._read_file(project_dir / "Sketch.md") or "",
            "final_package": self._read_file(project_dir / "FinalPackage.md") or "",
            # Defaults; overridden by project.json below.
            "current_phase": "loaded",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "rejection_feedback": {},
            "user_decisions": [],
            "core_intent": "",
            "user_query": "",
            "human_feedback": "",
        }

        metadata_file = project_dir / "project.json"
        if metadata_file.exists():
            try:
                with open(metadata_file, "r", encoding="utf-8") as f:
                    metadata = json.load(f)
                state["core_intent"] = metadata.get("core_intent", "")
                state["user_query"] = metadata.get("user_query", "")
                for k in ("current_phase", "supervisor_signal", "human_feedback",
                          "phase_retry_counts", "max_retries", "rejection_feedback"):
                    if k in metadata:
                        v = metadata[k]
                        if k in ("phase_retry_counts", "rejection_feedback") and v is not None:
                            state[k] = v
                        elif k == "max_retries":
                            if v is not None:
                                state[k] = v
                        else:
                            state[k] = v
            except (json.JSONDecodeError, IOError):
                pass

        return state

    def _read_frontend_legacy_or_manifest(self, project_dir: Path) -> str:
        """Reconstruct the in-memory frontend_code string from disk.

        Prefer the JSON manifest under Frontend/manifest.json; fall back to
        legacy Frontend.md if present.
        """
        manifest = project_dir / "Frontend" / "manifest.json"
        if manifest.exists():
            try:
                return manifest.read_text(encoding="utf-8")
            except IOError:
                pass
        return self._read_file(project_dir / "Frontend.md") or ""

    # ------------------------------------------------------------------ #
    # Manifest / artifact listing (Task 6 + list_artifacts tool)
    # ------------------------------------------------------------------ #

    def list_artifacts(self, project_name: str) -> Optional[List[Dict[str, Any]]]:
        """Return the manifest's artifact list for a project, or None if missing."""
        project_dir = self.base_dir / "projects" / self._sanitize_name(project_name)
        manifest = project_dir / "manifest.json"
        if not manifest.exists():
            return None
        try:
            with open(manifest, "r", encoding="utf-8") as f:
                data = json.load(f)
            return list(data.get("artifacts", []))
        except (json.JSONDecodeError, IOError):
            return None

    # ------------------------------------------------------------------ #
    # list_projects
    # ------------------------------------------------------------------ #

    def list_projects(self) -> list[str]:
        projects_dir = self.base_dir / "projects"
        if not projects_dir.exists():
            return []
        return [
            d.name for d in projects_dir.iterdir()
            if d.is_dir() and (d / "project.json").exists()
        ]

    # ------------------------------------------------------------------ #
    # Low-level helpers
    # ------------------------------------------------------------------ #

    def _save_document(self, directory: Path, filename: str, content: str) -> None:
        if content:
            with open(directory / filename, "w", encoding="utf-8") as f:
                f.write(content)

    def _read_file(self, path: Path) -> Optional[str]:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        return None

    def _save_json(self, path: Path, data: Any) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def _format_log(self, log: list) -> str:
        if not log:
            return "# Iteration Log\n\nNo iterations recorded."
        lines = ["# Iteration Log", ""]
        for entry in log:
            timestamp = entry.get("timestamp", "Unknown")
            agent = entry.get("agent", "Unknown")
            action = entry.get("action", "Unknown")
            reason = entry.get("reason", "")
            target = entry.get("target_doc", "")
            lines.append(f"## {timestamp} - {agent}")
            lines.append(f"**Action**: {action}")
            if target:
                lines.append(f"**Target**: {target}")
            if reason:
                lines.append(f"**Reason**: {reason}")
            lines.append("")
        return "\n".join(lines)

    def _parse_log(self, project_dir: Path) -> list:
        """Prefer iteration_log.json sidecar; fall back to parsing markdown."""
        sidecar = project_dir / "iteration_log.json"
        if sidecar.exists():
            try:
                with open(sidecar, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return data
            except (json.JSONDecodeError, IOError):
                pass
        # Legacy: parse the markdown rendering.
        return self._parse_log_markdown(project_dir / "IterationLog.md")

    def _parse_log_markdown(self, path: Path) -> list:
        content = self._read_file(path)
        if not content:
            return []
        log: List[Dict[str, Any]] = []
        entry: Dict[str, Any] = {}
        for line in content.split("\n"):
            line = line.strip()
            if line.startswith("## "):
                if entry:
                    log.append(entry)
                parts = line[3:].split(" - ", 1)
                entry = {
                    "timestamp": parts[0],
                    "agent": parts[1] if len(parts) > 1 else "",
                }
            elif line.startswith("**Action**:"):
                entry["action"] = line.split(":", 1)[1].strip()
            elif line.startswith("**Target**:"):
                entry["target_doc"] = line.split(":", 1)[1].strip()
            elif line.startswith("**Reason**:"):
                entry["reason"] = line.split(":", 1)[1].strip()
                entry.setdefault("resolution", "")
        if entry:
            log.append(entry)
        return log
