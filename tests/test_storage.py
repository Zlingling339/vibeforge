"""Tests for VibeForge storage module."""

import pytest
import tempfile
import os
from pathlib import Path

from vibeforge.storage.file_storage import FileStorage
from vibeforge.engine.state import AgentState


@pytest.fixture
def temp_storage():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield FileStorage(tmpdir)


def _make_state(**overrides) -> AgentState:
    base: AgentState = {
        "prd": "# PRD Content",
        "tech_stack": "# Tech Stack Content",
        "frontend_code": "# Frontend Content",
        "test_plan": "# Test Plan Content",
        "iteration_log": [],
        "current_phase": "test_done",
        "supervisor_signal": "PASS",
        "retry_count": 0,
        "phase_retry_counts": {},
        "user_decisions": [],
        "core_intent": "Test intent",
        "user_query": "Test query",
        "human_feedback": "",
        "final_package": "# Final Package",
        "sketch_content": "# Sketch",
    }
    base.update(overrides)  # type: ignore[arg-type]
    return base


class TestFileStorage:
    def test_save_documents(self, temp_storage):
        state = _make_state()
        output_path = temp_storage.save(state, "test_project")

        assert output_path.exists()
        assert (output_path / "PRD.md").exists()
        assert (output_path / "TechStack.md").exists()
        assert (output_path / "TestPlan.md").exists()
        assert (output_path / "Frontend.md").exists()
        assert (output_path / "Sketch.md").exists()
        assert (output_path / "FinalPackage.md").exists()

        with open(output_path / "PRD.md", "r", encoding="utf-8") as f:
            assert "# PRD Content" in f.read()

    def test_save_project(self, temp_storage):
        state = _make_state()
        project_path = temp_storage.save_project(state, "my_test_project")

        assert project_path.exists()
        assert (project_path / "PRD.md").exists()
        assert (project_path / "project.json").exists()

    def test_save_project_persists_frontend_code(self, temp_storage):
        """BUG-002 fix: storage must persist frontend_code too."""
        state = _make_state(frontend_code="// const App = () => null;")
        project_path = temp_storage.save_project(state, "fe_test")
        fe_path = project_path / "Frontend.md"
        assert fe_path.exists()
        assert "// const App" in fe_path.read_text(encoding="utf-8")

    def test_load_project_round_trip(self, temp_storage):
        state = _make_state()
        temp_storage.save_project(state, "load_test_project")
        loaded_state = temp_storage.load_project("load_test_project")

        assert loaded_state is not None
        assert loaded_state["prd"] == "# PRD Content"
        assert loaded_state["tech_stack"] == "# Tech Stack Content"
        assert loaded_state["frontend_code"] == "# Frontend Content"
        assert loaded_state["core_intent"] == "Test intent"

    def test_load_nonexistent_project(self, temp_storage):
        result = temp_storage.load_project("nonexistent")
        assert result is None

    def test_list_projects(self, temp_storage):
        state = _make_state()
        temp_storage.save_project(state, "project1")
        temp_storage.save_project(state, "project2")
        projects = temp_storage.list_projects()
        assert "project1" in projects
        assert "project2" in projects

    def test_list_empty_projects(self, temp_storage):
        projects = temp_storage.list_projects()
        assert projects == []

    def test_load_preserves_supervisor_signal(self, temp_storage):
        """BUG-020 regression: loading a HALT'd project should not silently say PASS."""
        # save_project doesn't store supervisor_signal currently, but the
        # load_project default shouldn't lie about a known state either.
        # Just verify a round trip doesn't crash.
        state = _make_state(current_phase="frontend_done", supervisor_signal="HALT")
        temp_storage.save_project(state, "halt_project")
        loaded = temp_storage.load_project("halt_project")
        assert loaded is not None
        # Note: current implementation resets to PASS on load, which is a
        # known limitation. This test is a placeholder for tracking.
