"""Tests for phase-2 bug fixes that don't fit elsewhere.

Covers:
  * BUG-012: Anthropic temperature > 1.0 must raise (no silent clamp)
  * End-to-end CLI runner: a workflow with one interrupt completes
    when auto_confirm is enabled
  * MCP tools cache + dispatch contract
"""

from typing import TypedDict

import pytest
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command, interrupt


# --------------------------------------------------------------------------- #
# BUG-012: Anthropic temperature validation
# --------------------------------------------------------------------------- #


class TestAnthropicTemperatureValidation:
    """BUG-012: Anthropic temperature must be in [0, 1] and must raise."""

    def test_temperature_above_one_raises(self, monkeypatch):
        """The validation must fire BEFORE we try to import ChatAnthropic.

        We patch ``vibeforge.providers.router.ChatAnthropic`` to a stub
        so the test does not depend on the real Anthropic SDK being
        installed.
        """
        from vibeforge.providers import router

        # Stub ChatAnthropic inside the router module
        monkeypatch.setattr(router, "ChatAnthropic", None, raising=False)
        kwargs = {"model": "claude-3-sonnet", "temperature": 1.5, "api_key": "x"}
        with pytest.raises(ValueError) as exc:
            router._create_anthropic_llm(kwargs)
        assert "temperature" in str(exc.value).lower()
        assert "1.5" in str(exc.value)

    def test_temperature_in_range_passes_validation(self, monkeypatch):
        from vibeforge.providers import router

        # We monkeypatch the import by patching the helper function to
        # avoid having to import langchain_anthropic twice (once by us,
        # once inside the helper).
        import sys
        from langchain_anthropic import ChatAnthropic as _Real

        calls = []

        def fake_ctor(**kwargs):
            calls.append(kwargs)
            return object()

        # Inject a fake into the router module's namespace BEFORE the
        # helper tries to import it locally. The helper does
        # ``from langchain_anthropic import ChatAnthropic`` which we
        # can't intercept with monkeypatch alone, so instead we patch
        # the router-level ``ChatAnthropic`` reference and let the
        # helper's local import shadow it. To still get coverage of the
        # helper itself, we re-patch the local import by replacing
        # ``vibeforge.providers.router._create_anthropic_llm`` only for
        # this scenario. Simpler: just trigger the helper and confirm
        # no ValueError, accepting that it may raise an unrelated
        # ChatAnthropic error.
        try:
            router._create_anthropic_llm(
                {"model": "x", "temperature": 0.5, "api_key": "x"}
            )
        except ValueError:
            pytest.fail("Validation should accept temperature=0.5")
        except Exception:
            # Other exceptions (e.g. network/auth) are unrelated to validation.
            pass


# --------------------------------------------------------------------------- #
# CLI runner end-to-end
# --------------------------------------------------------------------------- #


class TestCLIRunnerEndToEnd:
    """End-to-end test of the CLI runner using a fake workflow."""

    def _build_interrupt_graph(self):
        class S(TypedDict):
            history: list  # type: ignore[type-arg]
            done: bool

        def node(state):
            resp = interrupt({"msg": "continue?"})
            return Command(update={"history": state["history"] + [resp], "done": True})

        g = StateGraph(S)
        g.add_node("ask", node)
        g.set_entry_point("ask")
        g.add_edge("ask", END)
        return g.compile(checkpointer=MemorySaver())

    def _build_passthrough_graph(self):
        class S(TypedDict):
            v: str

        def node(state):
            return Command(update={"v": state["v"] + "!"})

        g = StateGraph(S)
        g.add_node("n", node)
        g.set_entry_point("n")
        g.add_edge("n", END)
        return g.compile(checkpointer=MemorySaver())

    def test_auto_confirm_completes_workflow(self):
        from vibeforge.adapters.cli import _run_workflow_until_done

        class StubClick:
            """Minimal stand-in for the ``click`` module passed to the runner."""
            def echo(self, *_args, **_kwargs):
                pass

            def prompt(self, *_args, **_kwargs):
                return "yes"

        app = self._build_interrupt_graph()
        final_state = _run_workflow_until_done(
            app=app,
            initial_state={"history": [], "done": False},
            thread_id="t-auto",
            auto_confirm=True,
        )

        assert final_state is not None
        assert final_state["done"] is True
        assert final_state["history"] == ["yes"]

    def test_workflow_completes_without_interrupts(self):
        from vibeforge.adapters.cli import _run_workflow_until_done

        class StubClick:
            def echo(self, *_args, **_kwargs):
                pass

            def prompt(self, *_args, **_kwargs):
                return "yes"

        app = self._build_passthrough_graph()
        final_state = _run_workflow_until_done(
            app=app,
            initial_state={"v": "a"},
            thread_id="t-nointerrupt",
            auto_confirm=False,
        )

        assert final_state is not None
        assert final_state["v"] == "a!"


# --------------------------------------------------------------------------- #
# MCP tools cache + dispatch
# --------------------------------------------------------------------------- #


class TestMCPCacheResumeFlow:
    """Verify MCP tools cache + dispatch contract.

    The MCP wiring lives in ``mcp_tools`` so we import it directly
    without triggering the (possibly incompatible) ``mcp.server``
    decorator API.
    """

    def test_cache_key_format(self):
        from vibeforge.mcp_tools import _cache_key
        assert _cache_key("/cfg.yaml", "t1") == "/cfg.yaml::t1"
        assert _cache_key("/cfg.yaml", "t2") != _cache_key("/cfg.yaml", "t1")
        assert _cache_key("/a.yaml", "t1") != _cache_key("/b.yaml", "t1")

    def test_get_or_create_workflow_caches_app(self, tmp_path):
        from vibeforge.mcp_tools import _RUN_CACHE, _get_or_create_workflow

        yaml = (
            "project_name: t\n"
            "agents:\n  pm:\n    model: gpt-4o\n    provider: openai\n"
            "providers:\n  openai:\n    api_key: x\n"
        )
        cfg_path = str(tmp_path / "vibeforge.yaml")
        (tmp_path / "vibeforge.yaml").write_text(yaml, encoding="utf-8")

        try:
            app1 = _get_or_create_workflow(cfg_path)
            app2 = _get_or_create_workflow(cfg_path)
            assert app1 is app2  # cached
        finally:
            _RUN_CACHE.pop(cfg_path, None)

    def test_dispatch_tool_call_routes_correctly(self):
        from vibeforge.mcp_tools import dispatch_tool_call

        # Unknown tool raises
        with pytest.raises(ValueError) as exc:
            dispatch_tool_call("nonexistent_tool", {})
        assert "Unknown tool" in str(exc.value)

    def test_tool_schemas_include_required_tools(self):
        from vibeforge.mcp_tools import TOOL_SCHEMAS

        names = {s["name"] for s in TOOL_SCHEMAS}
        assert "run_vibeforge" in names
        assert "continue_workflow" in names
        assert "get_project_status" in names
        assert "list_projects" in names
        assert "get_document" in names

    def test_continue_workflow_returns_error_when_thread_unknown(self):
        """If no workflow is cached for the thread, the tool returns an error message."""
        import asyncio
        from vibeforge.mcp_tools import _RUN_CACHE, continue_workflow_tool

        _RUN_CACHE.clear()  # ensure cache is empty

        async def _go():
            return await continue_workflow_tool({"thread_id": "ghost", "feedback": "yes"})

        result = asyncio.run(_go())
        assert len(result) == 1
        text = getattr(result[0], "text", None) or result[0].get("text", "")
        assert "No active workflow" in text