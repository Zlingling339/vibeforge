"""File storage for VibeForge documents."""

from pathlib import Path
from typing import Optional, Dict, Any
from datetime import datetime

from vibeforge.engine.state import AgentState


class FileStorage:
    """
    File storage handler for VibeForge documents.
    
    Saves and loads workflow state and generated documents.
    """
    
    def __init__(self, base_dir: str = "output"):
        """
        Initialize file storage.
        
        Args:
            base_dir: Base directory for storing output files
        """
        self.base_dir = Path(base_dir)
    
    def save(self, state: AgentState, output_dir: Optional[str] = None) -> Path:
        """
        Save the current state to files.

        Args:
            state: Current workflow state
            output_dir: Optional subdirectory within base_dir

        Returns:
            Path to the output directory
        """
        if output_dir:
            output_path = self.base_dir / output_dir
        else:
            # Create directory with timestamp
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = self.base_dir / f"vibeforge_{timestamp}"

        output_path.mkdir(parents=True, exist_ok=True)

        # Save individual documents
        self._save_document(output_path, "PRD.md", state.get("prd", ""))
        self._save_document(output_path, "TechStack.md", state.get("tech_stack", ""))
        self._save_document(output_path, "TestPlan.md", state.get("test_plan", ""))
        self._save_document(output_path, "Frontend.md", state.get("frontend_code", ""))  # BUG-002
        self._save_document(output_path, "IterationLog.md", self._format_log(state.get("iteration_log", [])))

        # Save final package if available
        if state.get("final_package"):
            self._save_document(output_path, "FinalPackage.md", state["final_package"])

        # Save sketch content if available
        if state.get("sketch_content"):
            self._save_document(output_path, "Sketch.md", state["sketch_content"])

        # Save metadata
        metadata = self._create_metadata(state)
        self._save_json(output_path / "metadata.json", metadata)

        return output_path

    def save_project(
        self,
        state: AgentState,
        project_name: str
    ) -> Path:
        """
        Save state to a named project directory.

        Args:
            state: Current workflow state
            project_name: Name of the project

        Returns:
            Path to the project directory
        """
        project_dir = self.base_dir / "projects" / project_name
        project_dir.mkdir(parents=True, exist_ok=True)

        # Save all documents
        self._save_document(project_dir, "PRD.md", state.get("prd", ""))
        self._save_document(project_dir, "TechStack.md", state.get("tech_stack", ""))
        self._save_document(project_dir, "TestPlan.md", state.get("test_plan", ""))
        self._save_document(project_dir, "Frontend.md", state.get("frontend_code", ""))  # BUG-002
        self._save_document(project_dir, "IterationLog.md", self._format_log(state.get("iteration_log", [])))

        if state.get("final_package"):
            self._save_document(project_dir, "FinalPackage.md", state["final_package"])

        if state.get("sketch_content"):
            self._save_document(project_dir, "Sketch.md", state["sketch_content"])

        # Update project metadata
        self._save_json(project_dir / "project.json", {
            "name": project_name,
            "core_intent": state.get("core_intent", ""),
            "user_query": state.get("user_query", ""),
            "last_modified": datetime.now().isoformat(),
            # BUG-020 fix: surface these so load_project can faithfully
            # restore the HALT / interrupt state of a paused run.
            "current_phase": state.get("current_phase", ""),
            "supervisor_signal": state.get("supervisor_signal", "PASS"),
            "human_feedback": state.get("human_feedback", ""),
            "max_retries": state.get("max_retries"),
            "phase_retry_counts": dict(state.get("phase_retry_counts") or {}),
            # BUG-013: persist the rejection index too so resumption sees
            # the supervisor's prior feedback without re-scanning the log.
            "rejection_feedback": dict(state.get("rejection_feedback") or {}),
        })

        return project_dir
    
    def load_project(self, project_name: str) -> Optional[AgentState]:
        """
        Load a project from disk.

        Args:
            project_name: Name of the project to load

        Returns:
            AgentState dict if project exists, None otherwise

        BUG-020 fix: this previously hard-coded ``current_phase = "loaded"``
        and ``supervisor_signal = "PASS"``. As a result, a project saved
        while HALTed (or paused on a human-confirm) would come back looking
        "all clear", and the user had no way to discover that the previous
        run actually escalated to a human decision.

        We now surface those fields from ``project.json`` so the caller
        can faithfully decide whether to resume or restart from scratch.
        """
        project_dir = self.base_dir / "projects" / project_name

        if not project_dir.exists():
            return None

        state: AgentState = {
            "prd": self._read_file(project_dir / "PRD.md") or "",
            "tech_stack": self._read_file(project_dir / "TechStack.md") or "",
            "frontend_code": self._read_file(project_dir / "Frontend.md") or "",  # BUG-002
            "test_plan": self._read_file(project_dir / "TestPlan.md") or "",
            "iteration_log": self._parse_log(project_dir / "IterationLog.md"),
            "sketch_content": self._read_file(project_dir / "Sketch.md") or "",
            "final_package": self._read_file(project_dir / "FinalPackage.md") or "",
            # Defaults; may be overridden by project.json below.
            "current_phase": "loaded",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "rejection_feedback": {},  # BUG-013 index
            "user_decisions": [],
            "core_intent": "",
            "user_query": "",
            "human_feedback": "",
            "final_package": "",  # populated above; double entry for clarity
        }

        # Load project metadata. Pop core fields first, then any
        # workflow-control fields (BUG-020) so a HALT state survives.
        metadata_file = project_dir / "project.json"
        if metadata_file.exists():
            try:
                import json
                with open(metadata_file, "r", encoding="utf-8") as f:
                    metadata = json.load(f)
                state["core_intent"] = metadata.get("core_intent", "")
                state["user_query"] = metadata.get("user_query", "")

                # Surface workflow-control fields if present.
                if "current_phase" in metadata:
                    state["current_phase"] = metadata["current_phase"]
                if "supervisor_signal" in metadata:
                    state["supervisor_signal"] = metadata["supervisor_signal"]
                if "human_feedback" in metadata:
                    state["human_feedback"] = metadata["human_feedback"]
                if "phase_retry_counts" in metadata:
                    counts = metadata["phase_retry_counts"]
                    if isinstance(counts, dict):
                        state["phase_retry_counts"] = counts
                if "max_retries" in metadata and metadata["max_retries"] is not None:
                    state["max_retries"] = metadata["max_retries"]
                if "rejection_feedback" in metadata:
                    rb = metadata["rejection_feedback"]
                    if isinstance(rb, dict):
                        state["rejection_feedback"] = rb
            except (json.JSONDecodeError, IOError):
                pass

        return state
    
    def list_projects(self) -> list[str]:
        """
        List all saved projects.
        
        Returns:
            List of project names
        """
        projects_dir = self.base_dir / "projects"
        
        if not projects_dir.exists():
            return []
        
        return [
            d.name for d in projects_dir.iterdir()
            if d.is_dir() and (d / "project.json").exists()
        ]
    
    def _save_document(self, directory: Path, filename: str, content: str) -> None:
        """Save a document to a file."""
        if content:
            file_path = directory / filename
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)
    
    def _read_file(self, path: Path) -> Optional[str]:
        """Read a file and return its contents."""
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        return None
    
    def _save_json(self, path: Path, data: Dict[str, Any]) -> None:
        """Save data as JSON."""
        import json
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    
    def _create_metadata(self, state: AgentState) -> Dict[str, Any]:
        """Create metadata from state."""
        return {
            "timestamp": datetime.now().isoformat(),
            "user_query": state.get("user_query", ""),
            "core_intent": state.get("core_intent", ""),
            "current_phase": state.get("current_phase", ""),
            "supervisor_signal": state.get("supervisor_signal", ""),
            "iteration_count": len(state.get("iteration_log", [])),
        }
    
    def _format_log(self, log: list) -> str:
        """Format iteration log as Markdown."""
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
            lines.append(f"**Reason**: {reason}")
            lines.append("")
        
        return "\n".join(lines)
    
    def _parse_log(self, path: Path) -> list:
        """Parse iteration log from Markdown file."""
        content = self._read_file(path)
        if not content:
            return []
        
        # Simple parsing - in production would be more robust
        log = []
        entry = {}
        
        for line in content.split("\n"):
            line = line.strip()
            if line.startswith("## "):
                if entry:
                    log.append(entry)
                # Extract timestamp
                parts = line[3:].split(" - ")
                entry = {
                    "timestamp": parts[0] if len(parts) > 0 else "",
                    "agent": parts[1] if len(parts) > 1 else "",
                }
            elif line.startswith("**Action**:"):
                entry["action"] = line.split(":", 1)[1].strip()
            elif line.startswith("**Target**:"):
                entry["target_doc"] = line.split(":", 1)[1].strip()
            elif line.startswith("**Reason**:"):
                entry["reason"] = line.split(":", 1)[1].strip()
                entry["resolution"] = ""
        
        if entry:
            log.append(entry)
        
        return log
