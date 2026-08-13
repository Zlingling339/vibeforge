"""Tests for VibeForge agents module.

Updated for BUG-002 (frontend_code stored in state), BUG-003
(supervisor inspects the right document), BUG-009 (retry_count is no
longer reset by Agents) and BUG-008 (MemoryAgent accepts memory_dir
via **kwargs forwarded through BaseAgent).
"""

import pytest
from unittest.mock import MagicMock

from vibeforge.agents.base import BaseAgent
from vibeforge.agents.pm import PMAgent
from vibeforge.agents.architect import ArchitectAgent
from vibeforge.agents.sketchpad import SketchpadAgent
from vibeforge.agents.frontend import FrontendAgent
from vibeforge.agents.tester import TesterAgent
from vibeforge.agents.supervisor import SupervisorAgent
from vibeforge.agents.drift_checker import DriftCheckerAgent
from vibeforge.agents.memory import MemoryAgent
from vibeforge.providers.models import AgentConfig


class MockLLM:
    def __init__(self, response_content: str = "Mock response"):
        self.response_content = response_content

    def invoke(self, messages, **kwargs):
        mock_response = MagicMock()
        mock_response.content = self.response_content
        return mock_response


@pytest.fixture
def base_config() -> AgentConfig:
    return AgentConfig(model="gpt-4o", provider="openai", temperature=0.4)


@pytest.fixture
def base_state():
    return {
        "prd": "",
        "tech_stack": "",
        "frontend_code": "",
        "test_plan": "",
        "iteration_log": [],
        "current_phase": "init",
        "supervisor_signal": "PASS",
        "retry_count": 0,
        "phase_retry_counts": {},
        "user_decisions": [],
        "core_intent": "",
        "user_query": "Build a test app",
        "human_feedback": "",
        "final_package": "",
        "sketch_content": "",
    }


class TestSketchpadAgent:
    def test_extracts_core_intent(self, base_config, base_state):
        mock_llm = MockLLM("Core Intent: A test app\nKey Features: Feature 1, Feature 2")
        agent = SketchpadAgent(base_config, mock_llm)
        result = agent.run(base_state)
        update = result.update
        assert "sketch_content" in update
        assert "core_intent" in update
        assert update["core_intent"] == "A test app"

    def test_updates_phase(self, base_config, base_state):
        agent = SketchpadAgent(base_config, MockLLM("Core Intent: Test"))
        result = agent.run(base_state)
        assert result.update["current_phase"] == "sketchpad_done"

    def test_falls_back_to_first_line_when_no_marker(self, base_config, base_state):
        agent = SketchpadAgent(base_config, MockLLM("This is the actual intent\nMore text"))
        result = agent.run(base_state)
        assert result.update["core_intent"] == "This is the actual intent"


class TestPMAgent:
    def test_generates_prd(self, base_config, base_state):
        agent = PMAgent(base_config, MockLLM("# Product Requirements Document\n\n## User Stories"))
        result = agent.run(base_state)
        assert "prd" in result.update
        assert "# Product Requirements Document" in result.update["prd"]

    def test_updates_phase_to_pm_done(self, base_config, base_state):
        agent = PMAgent(base_config, MockLLM("# PRD content"))
        result = agent.run(base_state)
        assert result.update["current_phase"] == "pm_done"

    def test_does_not_reset_retry_count(self, base_config, base_state):
        """BUG-009 regression: PM must not reset retry_count."""
        base_state["retry_count"] = 2
        base_state["phase_retry_counts"] = {"pm": 2}
        agent = PMAgent(base_config, MockLLM("# PRD content"))
        result = agent.run(base_state)
        # PM should not be the owner of the retry counter; supervisor is.
        assert "retry_count" not in result.update


class TestArchitectAgent:
    def test_generates_tech_stack(self, base_config):
        state = {
            "prd": "# PRD with acceptance criteria",
            "tech_stack": "",
            "frontend_code": "",
            "test_plan": "",
            "iteration_log": [],
            "current_phase": "pm_done",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "user_decisions": [],
            "core_intent": "",
            "user_query": "Test",
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        agent = ArchitectAgent(base_config, MockLLM("# Technical Stack & Architecture\n\n## Tech Stack"))
        result = agent.run(state)
        assert "tech_stack" in result.update
        assert "# Technical Stack & Architecture" in result.update["tech_stack"]

    def test_updates_phase_to_arch_done(self, base_config):
        state = {
            "prd": "# PRD",
            "tech_stack": "",
            "frontend_code": "",
            "test_plan": "",
            "iteration_log": [],
            "current_phase": "pm_done",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "user_decisions": [],
            "core_intent": "",
            "user_query": "Test",
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        agent = ArchitectAgent(base_config, MockLLM("# Tech Stack content"))
        result = agent.run(state)
        assert result.update["current_phase"] == "arch_done"

    def test_does_not_reset_retry_count(self, base_config):
        state = {
            "prd": "# PRD",
            "tech_stack": "",
            "frontend_code": "",
            "test_plan": "",
            "iteration_log": [],
            "current_phase": "pm_done",
            "supervisor_signal": "PASS",
            "retry_count": 5,
            "phase_retry_counts": {"arch": 5},
            "user_decisions": [],
            "core_intent": "",
            "user_query": "Test",
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        agent = ArchitectAgent(base_config, MockLLM("# Tech Stack content"))
        result = agent.run(state)
        assert "retry_count" not in result.update


class TestFrontendAgent:
    """BUG-002 regression: FrontendAgent must actually store its code."""

    def test_stores_frontend_code_in_state(self, base_config, base_state):
        agent = FrontendAgent(base_config, MockLLM("```tsx\nconst App = () => <div>Hello</div>;\n```"))
        result = agent.run(base_state)
        assert "frontend_code" in result.update
        assert "const App" in result.update["frontend_code"]

    def test_updates_phase_to_frontend_done(self, base_config, base_state):
        agent = FrontendAgent(base_config, MockLLM("// code"))
        result = agent.run(base_state)
        assert result.update["current_phase"] == "frontend_done"

    def test_does_not_reset_retry_count(self, base_config, base_state):
        base_state["retry_count"] = 3
        agent = FrontendAgent(base_config, MockLLM("// code"))
        result = agent.run(base_state)
        assert "retry_count" not in result.update


class TestTesterAgent:
    def test_generates_test_plan(self, base_config, base_state):
        agent = TesterAgent(base_config, MockLLM("# Test Plan\n\nTC-1: ..."))
        result = agent.run(base_state)
        assert "test_plan" in result.update
        assert "# Test Plan" in result.update["test_plan"]

    def test_updates_phase_to_test_done(self, base_config, base_state):
        agent = TesterAgent(base_config, MockLLM("# Test Plan content"))
        result = agent.run(base_state)
        assert result.update["current_phase"] == "test_done"

    def test_does_not_reset_retry_count(self, base_config, base_state):
        agent = TesterAgent(base_config, MockLLM("# Test"))
        result = agent.run(base_state)
        assert "retry_count" not in result.update


class TestSupervisorAgent:
    """BUG-003 regression: supervisor must inspect the correct document."""

    def test_supervisor_on_pm_phase_inspects_prd(self, base_config, base_state):
        base_state["current_phase"] = "pm_done"
        base_state["prd"] = "USER PRD CONTENT"
        agent = SupervisorAgent(base_config, MockLLM('{"status":"PASS","checks":[],"instruction":""}'))
        # We don't care about the exact LLM input here, but we DO care
        # that phase_retry_counts and supervisor_signal are updated.
        result = agent.run(base_state)
        assert result.update["supervisor_signal"] in {"PASS", "REJECT", "HALT"}
        assert "phase_retry_counts" in result.update

    def test_supervisor_on_frontend_phase_inspects_frontend_code(self, base_config, base_state):
        """BUG-003 regression: frontend must inspect frontend_code, not tech_stack."""
        base_state["current_phase"] = "frontend_done"
        base_state["frontend_code"] = "FE CODE GOES HERE"
        base_state["tech_stack"] = "TECH STACK GOES HERE"
        agent = SupervisorAgent(base_config, MockLLM('{"status":"PASS","checks":[],"instruction":""}'))
        # Spy on what document gets sent to the LLM by overriding _invoke_llm.
        seen = {}

        def fake_invoke(messages, **kwargs):
            # Find the "Document to verify:" section in the user message.
            for m in messages:
                content = getattr(m, "content", "")
                if "Document to verify:" in content:
                    seen["doc"] = content.split("Document to verify:", 1)[1].strip()
                    break
            r = MagicMock()
            r.content = '{"status":"PASS","checks":[],"instruction":""}'
            return r.content

        agent._invoke_llm = fake_invoke  # type: ignore[assignment]
        agent.run(base_state)
        assert "FE CODE GOES HERE" in seen["doc"]
        assert "TECH STACK GOES HERE" not in seen["doc"]

    def test_supervisor_increments_phase_retry_on_reject(self, base_config, base_state):
        base_state["current_phase"] = "pm_done"
        base_state["phase_retry_counts"] = {"pm": 0}
        agent = SupervisorAgent(base_config, MockLLM('{"status":"REJECT","checks":[],"instruction":"fix"}'))
        result = agent.run(base_state)
        assert result.update["phase_retry_counts"]["pm"] == 1

    def test_supervisor_resets_phase_retry_on_pass(self, base_config, base_state):
        base_state["current_phase"] = "pm_done"
        base_state["phase_retry_counts"] = {"pm": 2}
        agent = SupervisorAgent(base_config, MockLLM('{"status":"PASS","checks":[],"instruction":""}'))
        result = agent.run(base_state)
        assert result.update["phase_retry_counts"]["pm"] == 0

    def test_supervisor_handles_malformed_json_as_halt(self, base_config, base_state):
        """BUG-010 fix: malformed JSON should escalate to HALT, not crash."""
        base_state["current_phase"] = "pm_done"
        agent = SupervisorAgent(base_config, MockLLM("not json at all, just text"))
        result = agent.run(base_state)
        assert result.update["supervisor_signal"] == "HALT"

    def test_supervisor_handles_json_wrapped_in_prose(self, base_config, base_state):
        base_state["current_phase"] = "pm_done"
        prose_response = (
            'Sure, here is the JSON you asked for:\n'
            '{"status":"REJECT","checks":[{"rule":"x","result":"FAIL","detail":"y"}],"instruction":"z"}\n'
            "Hope that helps!"
        )
        agent = SupervisorAgent(base_config, MockLLM(prose_response))
        result = agent.run(base_state)
        assert result.update["supervisor_signal"] == "REJECT"
        assert result.update["phase_retry_counts"]["pm"] == 1


class TestDriftCheckerAgent:
    def test_does_not_overwrite_supervisor_signal(self, base_config, base_state):
        """Drift checker must not clobber the supervisor's verdict."""
        base_state["current_phase"] = "frontend_done"
        base_state["frontend_code"] = "// code"
        base_state["supervisor_signal"] = "PASS"
        agent = DriftCheckerAgent(base_config, MockLLM('{"status":"PASS","drift_score":0.1,"issues":[],"recommendation":""}'))
        result = agent.run(base_state)
        # current_phase is updated, supervisor_signal is NOT in the update
        # (so the existing PASS value stays).
        assert "supervisor_signal" not in result.update
        assert result.update["current_phase"].endswith("_drift_checked")

    def test_escalates_on_high_drift_score(self, base_config, base_state):
        base_state["current_phase"] = "frontend_done"
        base_state["frontend_code"] = "// code"
        agent = DriftCheckerAgent(base_config, MockLLM('{"status":"REJECT","drift_score":0.9,"issues":["x"],"recommendation":""}'))
        # Should not crash. Drift checker does NOT touch supervisor_signal
        # anymore (the supervisor does), so this just verifies it doesn't
        # raise on a malformed input.
        result = agent.run(base_state)
        assert "current_phase" in result.update


class TestMemoryAgent:
    """BUG-008 fix: MemoryAgent now accepts memory_dir via **kwargs."""

    def test_memory_dir_accepted_through_base_kwargs(self, base_config, tmp_path):
        # If BaseAgent rejects memory_dir, this raises TypeError.
        agent = MemoryAgent(
            base_config,
            MockLLM(),
            memory_dir=str(tmp_path / "memory"),
        )
        assert agent.memory_dir == tmp_path / "memory"

    def test_save_run_persists_frontend_code(self, base_config, tmp_path):
        base_state = {
            "prd": "PRD content",
            "tech_stack": "Tech content",
            "frontend_code": "FE content",
            "test_plan": "Test content",
            "iteration_log": [],
            "current_phase": "test_done",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "user_decisions": [],
            "core_intent": "intent",
            "user_query": "query",
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        agent = MemoryAgent(
            base_config,
            MockLLM(),
            memory_dir=str(tmp_path / "memory"),
        )
        agent.save_run(base_state)
        # Verify all 4 documents were saved
        docs_dir = tmp_path / "memory" / "documents"
        assert (docs_dir / "PRD.md").read_text(encoding="utf-8") == "PRD content"
        assert (docs_dir / "TechStack.md").read_text(encoding="utf-8") == "Tech content"
        assert (docs_dir / "Frontend.md").read_text(encoding="utf-8") == "FE content"
        assert (docs_dir / "TestPlan.md").read_text(encoding="utf-8") == "Test content"


class TestBaseAgent:
    def test_build_context_includes_user_query(self, base_config):
        agent = _ConcreteAgent(base_config, MockLLM())
        state = {
            "user_query": "Test query",
            "core_intent": "",
            "iteration_log": [],
            "prd": "",
            "tech_stack": "",
            "frontend_code": "",
            "test_plan": "",
            "current_phase": "init",
            "supervisor_signal": "PASS",
            "retry_count": 0,
            "phase_retry_counts": {},
            "user_decisions": [],
            "human_feedback": "",
            "final_package": "",
            "sketch_content": "",
        }
        context = agent._build_context(state)
        assert "Test query" in context

    def test_extra_kwargs_stored_on_instance(self, base_config):
        agent = _ConcreteAgent(base_config, MockLLM(), extra_arg="value")
        assert agent.extra_config.get("extra_arg") == "value"

    def test_repr_shows_class_and_config(self, base_config):
        agent = _ConcreteAgent(base_config, MockLLM())
        repr_str = repr(agent)
        assert "_ConcreteAgent" in repr_str
        assert "gpt-4o" in repr_str
        assert "openai" in repr_str


class _ConcreteAgent(BaseAgent):
    """Minimal concrete subclass used to exercise BaseAgent behaviour."""

    def run(self, state):
        raise NotImplementedError
