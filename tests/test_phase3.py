"""Tests for Phase 3 bug fixes.

This test suite covers the regression-fixes shipped in stage 3:

* BUG-013  iteration_log O(n²) -> rejection_feedback index
* BUG-015  human_feedback semantics (consume-and-clear)
* BUG-016  state field type validation
* BUG-020  load_project preserves HALT signal
* BUG-021  LLMRouter caches across workflow rebuilds
* BUG-024  graph.py uses 'frontend' / 'tester' config keys
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest

from vibeforge.agents.pm import (
    _build_user_message,
    _collect_rejections,
    _consume_human_feedback,
    _format_previous_rejections,
)
from vibeforge.engine.state import AgentState
from vibeforge.engine.state_utils import (
    as_dict,
    as_int,
    as_list,
    as_text,
)
from vibeforge.providers.models import AgentConfig, ProviderConfig
from vibeforge.providers.router import LLMRouter
from vibeforge.storage.file_storage import FileStorage


# =============================================================================
# BUG-013: rejection_feedback index
# =============================================================================


class TestRejectionFeedbackIndex:
    """The supervisor must append to rejection_feedback[target_doc]; the
    producer agents must read from the index in O(1)."""

    def test_collect_rejections_uses_index(self):
        state: AgentState = {
            "iteration_log": [],
            "rejection_feedback": {
                "prd": [
                    {"reason": "Add AC for X", "timestamp": "t1", "target_doc": "prd"},
                    {"reason": "Quantify success metrics", "timestamp": "t2", "target_doc": "prd"},
                ],
                "tech_stack": [
                    {"reason": "Map to AC", "timestamp": "t3", "target_doc": "tech_stack"},
                ],
            },
        }
        reasons = _collect_rejections(state, "prd")
        assert reasons == ["Add AC for X", "Quantify success metrics"]

    def test_collect_rejections_falls_back_to_iteration_log(self):
        """For runs that pre-date the index, fall back to scanning the log."""
        state: AgentState = {
            "iteration_log": [
                {
                    "agent": "supervisor",
                    "action": "REJECT",
                    "target_doc": "prd",
                    "reason": "Legacy rejection",
                },
                {
                    "agent": "supervisor",
                    "action": "PASS",
                    "target_doc": "prd",
                    "reason": "All good",
                },
            ],
            "rejection_feedback": {},  # empty index
        }
        reasons = _collect_rejections(state, "prd")
        assert reasons == ["Legacy rejection"]

    def test_collect_rejections_ignores_other_targets(self):
        state: AgentState = {
            "iteration_log": [],
            "rejection_feedback": {
                "tech_stack": [{"reason": "Other doc"}],
            },
        }
        assert _collect_rejections(state, "prd") == []

    def test_format_previous_rejections_section(self):
        body = _format_previous_rejections(["reason A", "reason B"])
        assert "## Previous Rejections" in body
        assert "- reason A" in body
        assert "- reason B" in body
        assert _format_previous_rejections([]) == ""

    def test_build_user_message_layout(self):
        msg = _build_user_message(
            "Pre",
            ["r1"],
            "fb",
        )
        assert msg.startswith("Pre")
        assert "## Previous Rejections" in msg
        assert "## User Feedback" in msg


# =============================================================================
# BUG-015: human_feedback is consumed exactly once
# =============================================================================


class TestHumanFeedbackConsume:
    """``_consume_human_feedback`` must return a clear-on-write command."""

    def test_consume_returns_value_and_clear(self):
        state: AgentState = {"human_feedback": "make it blue"}
        value, cmd = _consume_human_feedback(state)
        assert value == "make it blue"
        assert cmd.update == {"human_feedback": ""}

    def test_consume_when_empty(self):
        state: AgentState = {"human_feedback": ""}
        value, cmd = _consume_human_feedback(state)
        assert value == ""
        assert cmd.update == {}

    def test_consume_when_none(self):
        state: AgentState = {"human_feedback": None}
        value, cmd = _consume_human_feedback(state)
        assert value == ""
        assert cmd.update == {}


# =============================================================================
# BUG-016: state field type validation helpers
# =============================================================================


class TestStateUtils:
    """``as_text``/``as_list``/``as_dict``/``as_int`` must coerce safely."""

    def test_as_text_handles_none(self, caplog):
        with caplog.at_level("WARNING"):
            result = as_text(None, field="prd")
        assert result == ""
        assert any("BUG-016" in r.message for r in caplog.records)

    def test_as_text_handles_non_str(self):
        assert as_text(123, field="x") == "123"

    def test_as_text_keeps_str(self):
        assert as_text("hello", field="x") == "hello"

    def test_as_list_handles_none(self):
        assert as_list(None) == []

    def test_as_list_rejects_string(self, caplog):
        with caplog.at_level("WARNING"):
            assert as_list("oops") == []
        assert any("BUG-016" in r.message for r in caplog.records)

    def test_as_list_keeps_list(self):
        assert as_list([1, 2, 3]) == [1, 2, 3]

    def test_as_dict_handles_none(self):
        assert as_dict(None) == {}

    def test_as_dict_rejects_non_dict(self, caplog):
        with caplog.at_level("WARNING"):
            assert as_dict([1, 2]) == {}
        assert any("BUG-016" in r.message for r in caplog.records)

    def test_as_int_handles_none(self):
        assert as_int(None, default=5) == 5

    def test_as_int_handles_garbage(self, caplog):
        with caplog.at_level("WARNING"):
            assert as_int("not a number", default=2, field="retry_count") == 2
        assert any("BUG-016" in r.message for r in caplog.records)

    def test_as_int_keeps_valid(self):
        assert as_int(7) == 7


# =============================================================================
# BUG-020: load_project preserves HALT signal and metadata
# =============================================================================


class TestFileStorageHaltPreservation:
    """Saving a HALTed project must round-trip the HALT signal."""

    def test_load_project_preserves_halt_signal(self, tmp_path: Path):
        storage = FileStorage(base_dir=str(tmp_path))
        state: AgentState = {
            "prd": "draft",
            "tech_stack": "stack",
            "frontend_code": "fe",
            "test_plan": "tp",
            "iteration_log": [
                {"agent": "supervisor", "action": "HALT",
                 "target_doc": "prd", "reason": "x", "resolution": ""}
            ],
            "current_phase": "human_confirm_final",
            "supervisor_signal": "HALT",
            "retry_count": 0,
            "phase_retry_counts": {"pm": 1},
            "rejection_feedback": {"prd": [{"reason": "x"}]},
            "user_decisions": [],
            "core_intent": "an intent",
            "user_query": "a query",
            "human_feedback": "please review",
            "final_package": "",
            "sketch_content": "",
        }
        storage.save_project(state, "halted_app")
        loaded = storage.load_project("halted_app")
        assert loaded is not None
        assert loaded["supervisor_signal"] == "HALT"          # BUG-020
        assert loaded["current_phase"] == "human_confirm_final"
        assert loaded["phase_retry_counts"] == {"pm": 1}
        assert loaded["human_feedback"] == "please review"
        assert loaded["rejection_feedback"] == {"prd": [{"reason": "x"}]}

    def test_load_project_defaults_to_pass(self, tmp_path: Path):
        """A brand-new project (no metadata fields) must default to PASS and
        a "loaded" placeholder phase so the user can spot that nothing is
        actively running."""
        storage = FileStorage(base_dir=str(tmp_path))
        # Don't call save_project; write project.json manually so it has
        # only the legacy keys.
        import json
        project_dir = tmp_path / "projects" / "legacy_app"
        project_dir.mkdir(parents=True, exist_ok=True)
        (project_dir / "project.json").write_text(
            json.dumps({"name": "legacy_app", "core_intent": "ci", "user_query": "q"})
        )

        loaded = storage.load_project("legacy_app")
        assert loaded is not None
        assert loaded["supervisor_signal"] == "PASS"
        assert loaded["current_phase"] == "loaded"
        assert loaded["rejection_feedback"] == {}


# =============================================================================
# BUG-021: LLMRouter reuses LLM instances
# =============================================================================


class TestLLMRouterCaching:
    """Calling ``get_llm`` with identical configs must return the same instance."""

    def test_router_caches_by_provider_model(self):
        provider = ProviderConfig(api_key="fake")
        cfg_a = AgentConfig(model="m1", provider="openai")
        cfg_b = AgentConfig(model="m1", provider="openai")
        cfg_c = AgentConfig(model="m2", provider="openai")

        router = LLMRouter({"openai": provider})

        # Patch create_llm to count calls and produce distinct sentinel objects.
        from vibeforge.providers import router as router_module
        calls: list = []

        def fake_create(cfg, providers):
            calls.append((cfg.provider, cfg.model))
            return MagicMock(name=f"llm::{cfg.provider}::{cfg.model}")

        original = router_module.create_llm
        router_module.create_llm = fake_create
        try:
            llm_a1 = router.get_llm(cfg_a)
            llm_a2 = router.get_llm(cfg_b)
            llm_c = router.get_llm(cfg_c)
        finally:
            router_module.create_llm = original

        # Same provider+model -> cached -> same instance
        assert llm_a1 is llm_a2
        # Different model -> new instance
        assert llm_c is not llm_a1
        # create_llm should have been called only twice (m1, m2)
        assert calls == [("openai", "m1"), ("openai", "m2")]

    def test_clear_cache_forces_recreate(self):
        provider = ProviderConfig(api_key="fake")
        router = LLMRouter({"openai": provider})

        from vibeforge.providers import router as router_module
        calls: list = []

        def fake_create(cfg, providers):
            calls.append(1)
            return MagicMock(name="x")

        original = router_module.create_llm
        router_module.create_llm = fake_create
        try:
            cfg = AgentConfig(model="m1", provider="openai")
            router.get_llm(cfg)
            router.get_llm(cfg)  # cached
            assert len(calls) == 1
            router.clear_cache()
            router.get_llm(cfg)  # rebuild
            assert len(calls) == 2
        finally:
            router_module.create_llm = original


# =============================================================================
# BUG-024: graph uses canonical config keys
# =============================================================================


class TestGraphConfigKeys:
    """``_initialize_agents`` must read ``frontend`` and ``tester`` config keys."""

    def test_initialize_agents_accepts_canonical_keys(self):
        from vibeforge.engine.graph import _initialize_agents

        agent_configs = {
            "pm": AgentConfig(model="x", provider="p"),
            "architect": AgentConfig(model="x", provider="p"),
            "frontend": AgentConfig(model="x", provider="p"),
            "tester": AgentConfig(model="x", provider="p"),
            "supervisor": AgentConfig(model="x", provider="p"),
            "drift_checker": AgentConfig(model="x", provider="p"),
        }
        providers = {"p": ProviderConfig(api_key="k")}

        # Stub LLM creation: every agent gets a sentinel object so we can
        # verify the graph wires them up without touching a real provider.
        from vibeforge.providers import router as router_module
        def fake_create(cfg, providers):
            return MagicMock(name=f"llm::{cfg.model}")
        original = router_module.create_llm
        router_module.create_llm = fake_create
        try:
            agents = _initialize_agents(agent_configs, providers)
        finally:
            router_module.create_llm = original

        assert "frontend" in agents
        assert "tester" in agents
        # Each agent has an LLM attached.
        for name, agent in agents.items():
            assert agent.llm is not None, f"agent {name} missing LLM"

    def test_initialize_agents_falls_back_to_legacy_keys(self):
        """If only the legacy ``frontend_dev``/``test_dev`` keys are present,
        the graph still wires up the frontend and tester agents."""
        from vibeforge.engine.graph import _initialize_agents

        agent_configs = {
            "pm": AgentConfig(model="x", provider="p"),
            "frontend_dev": AgentConfig(model="x", provider="p"),
            "test_dev": AgentConfig(model="x", provider="p"),
        }
        providers = {"p": ProviderConfig(api_key="k")}

        from vibeforge.providers import router as router_module
        router_module.create_llm = lambda cfg, providers: MagicMock()
        try:
            agents = _initialize_agents(agent_configs, providers)
        finally:
            pass

        assert "frontend" in agents
        assert "tester" in agents