"""
End-to-end mock integration test — no real LLM calls.

Spatches the LLM router so every agent gets a deterministic
mock that returns "PASS" / valid content so the graph can run
all the way to END.

Goals:
  1. Verify the graph compiles without import errors.
  2. Walk every node path at least once.
  3. Catch AttributeError / TypeError / KeyError / etc. that only
     surface at runtime (e.g. wrong field names, missing state keys,
     broken condition functions).
"""

import sys
import traceback
from typing import Any

# ── Mock LLM ──────────────────────────────────────────────────────────────────

class MockLLM:
    """
    Returns a deterministic structured response that satisfies every agent.

    Each agent's supervisor is expected to return a JSON blob:
        {"status": "PASS", "checks": [], "instruction": ""}
    The content field below is what goes into response.content.
    """

    def __init__(
        self,
        response_content: str = '{"status":"PASS","checks":[],"instruction":""}',
    ):
        self.response_content = response_content

    def invoke(self, messages, **kwargs):
        class _R:
            content = self.response_content
        return _R()


# Always-PASS supervisor for every phase
PASS = MockLLM('{"status":"PASS","checks":[],"instruction":""}')

# Structured content for document-generating agents
SKETCHPAD_RESP = MockLLM("Core Intent: Hello World Web Page\nKey Features: simple, single-page")
PRD_RESP        = MockLLM("# Product Requirements Document\n\n## Overview\nA hello world page.")
ARCH_RESP       = MockLLM("# Technical Stack & Architecture\n\n## Stack\n- HTML/CSS/JS")
FE_RESP         = MockLLM("```html\n<!DOCTYPE html>\n<html><body><h1>Hello World</h1></body></html>\n```")
TEST_RESP       = MockLLM("# Test Plan\n\n## TC-1\nLoad the page and verify h1 text.")


# ── Provider overrides ────────────────────────────────────────────────────────

from vibeforge.providers import models as _m

_ORIGINAL_CREATE_LLM = None  # set after import
_RESTORE_ROUTER = False

_original_get_llm = None  # defined here so _install_patches can close over it

def _install_patches():
    global _ORIGINAL_CREATE_LLM, _RESTORE_ROUTER
    import vibeforge.providers.router as _router
    global _original_get_llm
    _ORIGINAL_CREATE_LLM = _router.create_llm
    _original_get_llm = _router.LLMRouter.get_llm
    _router.create_llm = _patched_create_llm
    _router.LLMRouter.get_llm = lambda self, cfg: _patched_create_llm(cfg, self.providers)
    _RESTORE_ROUTER = True

def _remove_patches():
    global _ORIGINAL_CREATE_LLM, _RESTORE_ROUTER
    if _RESTORE_ROUTER:
        import vibeforge.providers.router as _router
        _router.create_llm = _ORIGINAL_CREATE_LLM
        _router.LLMRouter.get_llm = _original_get_llm
        _RESTORE_ROUTER = False

def _patched_create_llm(agent_config: _m.AgentConfig, providers: dict) -> Any:
    """Return a MockLLM instead of calling the real LLM factories."""
    name = agent_config.provider
    if name == "pm":
        return PRD_RESP
    elif name == "supervisor":
        return PASS
    elif name == "drift_checker":
        return PASS
    elif name == "architect":
        return ARCH_RESP
    elif name == "frontend":
        return FE_RESP
    elif name == "tester":
        return TEST_RESP
    elif name in ("sketchpad", "memory"):
        return SKETCHPAD_RESP
    else:
        return PASS


# ── Import after monkey-patch so the patched version is used everywhere ─────────

_install_patches()

# ── Mock storage (avoid file system) ─────────────────────────────────────────

import vibeforge.storage.file_storage as _fs

_original_save_project = _fs.FileStorage.save_project
_original_load_project = _fs.FileStorage.load_project
_original_list_projects = _fs.FileStorage.list_projects

_IN_MEMORY: dict[str, dict] = {}

def _mock_save_project(self, state: dict, project_slug: str) -> Any:
    _IN_MEMORY[project_slug] = state
    from pathlib import Path
    return Path("mock://").parent / project_slug  # return Path

def _mock_load_project(self, project_name: str) -> dict:
    return _IN_MEMORY.get(project_name)

def _mock_list_projects(self) -> list[str]:
    return list(_IN_MEMORY.keys())

_fs.FileStorage.save_project = _mock_save_project
_fs.FileStorage.load_project = _mock_load_project
_fs.FileStorage.list_projects = _mock_list_projects


# ── Patch MemoryAgent so it doesn't touch disk ─────────────────────────────────

import vibeforge.agents.memory as _mem

_mem.MemoryAgent.save_run = lambda self, state: None


# ── Run the workflow ───────────────────────────────────────────────────────────

def run_and_report():
    from vibeforge.config import Config
    from vibeforge.providers.models import AgentConfig, ProviderConfig
    from vibeforge.engine.graph import create_workflow
    from langgraph.types import Command

    cfg = Config(
        project_name="MockTest",
        agents={
            "pm":          AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
            "supervisor":  AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
            "drift_checker": AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
            "architect":   AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
            "frontend":    AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
            "tester":      AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
            "sketchpad":   AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
            "memory":      AgentConfig(model="gpt-4o", provider="openai", temperature=0.4),
        },
        providers={
            "openai": ProviderConfig(api_key="mock-key"),
        },
    )

    print("\n> Compiling workflow graph...")
    try:
        app = create_workflow(cfg.agents, cfg.providers)
        print("  [OK] Graph compiled successfully")
    except Exception:
        print("  [FAIL] Graph compilation FAILED:")
        traceback.print_exc()
        return

    # Build initial state
    from vibeforge.engine.state import AgentState
    initial_state: AgentState = {
        "prd": "",
        "tech_stack": "",
        "frontend_code": "",
        "test_plan": "",
        "iteration_log": [],
        "current_phase": "init",
        "supervisor_signal": "PASS",
        "retry_count": 0,
        "phase_retry_counts": {},
        "rejection_feedback": {},
        "user_decisions": [],
        "core_intent": "",
        "user_query": "Hello World Web Page",
        "human_feedback": "",
        "final_package": "",
        "sketch_content": "",
    }

    thread_id = "mock_test_thread"
    config = {"configurable": {"thread_id": thread_id}}

    # Drain the stream, re-injecting "yes" for every interrupt.
    pass_count = 0
    error_count = 0
    interrupts_seen = 0
    nodes_visited: set[str] = set()
    max_passes = 60

    print("\n> Streaming workflow...")
    for pass_num in range(1, max_passes + 1):
        try:
            events = list(app.stream(initial_state, config=config))
        except Exception as e:
            error_count += 1
            print(f"\n  [FAIL] Pass {pass_num} -- stream raised: {e.__class__.__name__}: {e}")
            traceback.print_exc()
            break

        if not events:
            print("  [OK] Stream exhausted (END reached)")
            break

        for event in events:
            for node_name, value in event.items():
                nodes_visited.add(node_name)
                if isinstance(value, dict) and "current_phase" in value:
                    print(f"  [{node_name}] phase={value['current_phase']}  signal={value.get('supervisor_signal','?')}")

            # Detect interrupt nodes — they raise GraphInterrupt inside stream,
            # but LangGraph also surfaces them as {"__interrupt__": ...} in the
            # event dict.  If we see the key we re-inject "yes".
            if "__interrupt__" in event:
                interrupts_seen += 1
                payload = event["__interrupt__"]
                # Pull resume value from the interrupt (if any) or default to "yes"
                resume_val = payload.get("resume") if isinstance(payload, dict) else "yes"
                print(f"  [WAIT] interrupt #{interrupts_seen}: resuming with '{resume_val}'")
                initial_state = Command(resume=resume_val or "yes")
                break  # exit event loop, restart stream with resume

        # Check if we already got END
        for event in events:
            if event == {} or (isinstance(event, dict) and len(event) == 0):
                pass
        # Safe: check snapshot
        try:
            snap = app.get_state(config)
            if snap and getattr(snap, "next", None) is None:
                vals = dict(snap.values) if snap and getattr(snap, "values", None) else {}
                print(f"\n  [OK] Workflow ended.  final_phase={vals.get('current_phase')}  signal={vals.get('supervisor_signal')}")
                break
        except Exception:
            pass

        pass_count += 1
        # After last event, try to get state
        try:
            snap = app.get_state(config)
            if snap and getattr(snap, "next", None) in ((), [], None) and pass_num > 1:
                vals = dict(snap.values) if snap and getattr(snap, "values", None) else {}
                # if we saw an interrupt, break after re-injecting
                pass
        except Exception:
            pass
    else:
        print(f"\n  [WARN] Reached max passes ({max_passes}) without terminating")

    # ── Report ──────────────────────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  Passes used    : {pass_count}")
    print(f"  Errors         : {error_count}")
    print(f"  Interrupts hit : {interrupts_seen}")
    print(f"  Nodes visited  : {sorted(nodes_visited)}")
    print(f"  In-memory store : {list(_IN_MEMORY.keys())}")

    if error_count:
        print("\n  BUG SUMMARY (errors raised during execution):")
        print("  (Full tracebacks printed above)")
        _remove_patches()
        sys.exit(1)
    else:
        print("\n  [OK] No exceptions raised -- graph executed cleanly.")
    _remove_patches()


if __name__ == "__main__":
    run_and_report()
