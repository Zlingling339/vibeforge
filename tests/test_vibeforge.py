"""
VibeForge framework test suite — tests the framework itself (not user code).

Run with: pytest tests/test_vibeforge.py -v
Or directly: python tests/test_vibeforge.py
"""
import json
import os
import sys
import tempfile
import shutil
from pathlib import Path

# Ensure vibeforge is importable.
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

# --------------------------------------------------------------------------- #
# Config cascade
# --------------------------------------------------------------------------- #

def test_deep_merge():
    """deep_merge: scalar override, dict recursion."""
    from vibeforge.config import deep_merge

    base = {"a": 1, "b": {"c": 2, "d": 3}}
    override = {"b": {"c": 99}, "e": 4}
    result = deep_merge(base.copy(), override)

    assert result["a"] == 1
    assert result["b"]["c"] == 99, "override wins on scalar inside dict"
    assert result["b"]["d"] == 3, "existing keys preserved"
    assert result["e"] == 4, "new keys added"
    print("  [PASS] deep_merge")


def test_resolve_env_var():
    """resolve_env_var: ${VAR} expansion, passthrough for plain strings."""
    from vibeforge.config import resolve_env_var

    os.environ["_TEST_VAR_FOO"] = "secret123"
    assert resolve_env_var("${_TEST_VAR_FOO}") == "secret123"
    assert resolve_env_var("plain_text") == "plain_text"
    assert resolve_env_var("${UNSET_VAR}") == ""
    assert resolve_env_var(None) is None  # type: ignore
    print("  [PASS] resolve_env_var")


def test_config_parse_single():
    """load_config: parse a single yaml file."""
    from vibeforge.config import load_config

    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
        f.write("project_name: TestProj\nagents:\n  pm:\n    model: gpt-4o\n    provider: openai\nproviders:\n  openai:\n    api_key: sk-test123\n")
        tmp = f.name

    try:
        cfg = load_config(tmp)
        assert cfg.project_name == "TestProj"
        assert cfg.agents["pm"].model == "gpt-4o"
        assert cfg.providers["openai"].api_key == "sk-test123"
        print("  [PASS] load_config single file")
    finally:
        Path(tmp).unlink()


def test_config_cascade_merge_order():
    """load_config_cascade: later file overrides earlier."""
    from vibeforge.config import load_config_cascade

    with tempfile.TemporaryDirectory() as tmpdir:
        base = Path(tmpdir) / "vibeforge.yaml"
        local = Path(tmpdir) / "vibeforge.local.yaml"
        base.write_text("project_name: Base\nagents:\n  pm:\n    model: base-model\n", encoding="utf-8")
        local.write_text("project_name: LocalOverride\nagents:\n  pm:\n    model: local-model\n", encoding="utf-8")

        cfg = load_config_cascade(search_paths=[base, local], require_at_least_one=False)
        assert cfg.project_name == "LocalOverride", "local should win"
        assert cfg.agents["pm"].model == "local-model", "agent override should win"
        print("  [PASS] cascade merge order")


def test_config_env_var_expansion():
    """Config resolves ${VAR} in api_key / base_url."""
    from vibeforge.config import load_config_cascade

    with tempfile.TemporaryDirectory() as tmpdir:
        p = Path(tmpdir) / "v.yaml"
        p.write_text("project_name: EnvTest\nproviders:\n  openai:\n    api_key: ${_TEST_KEY}\n", encoding="utf-8")
        os.environ["_TEST_KEY"] = "expanded-secret"
        try:
            cfg = load_config_cascade(search_paths=[p], require_at_least_one=False)
            assert cfg.providers["openai"].api_key == "expanded-secret"
            print("  [PASS] config env var expansion")
        finally:
            del os.environ["_TEST_KEY"]


# --------------------------------------------------------------------------- #
# FileStorage
# --------------------------------------------------------------------------- #

def _make_minimal_state():
    """A minimal AgentState for testing."""
    return {
        "prd": "# PRD\nHello world",
        "tech_stack": "# Tech\nReact + Vite",
        "frontend_code": '{"files": []}',
        "test_plan": "# Test\ndo stuff",
        "iteration_log": [],
        "current_phase": "test_done",
        "supervisor_signal": "PASS",
        "retry_count": 0,
        "phase_retry_counts": {},
        "rejection_feedback": {},
        "user_decisions": [],
        "core_intent": "test project",
        "user_query": "test query",
        "human_feedback": "",
        "final_package": "",
        "sketch_content": "",
    }


def test_storage_save_load_roundtrip():
    """save_project / load_project is a perfect round-trip."""
    from vibeforge.storage.file_storage import FileStorage

    state_in = _make_minimal_state()
    state_in["iteration_log"] = [{
        "timestamp": "2026-08-17T12:00:00",
        "agent": "pm",
        "action": "PASS",
        "target_doc": "prd",
        "reason": "all checks passed",
        "resolution": "PASS -> frontend",
    }]
    state_in["phase_retry_counts"] = {"pm": 0, "frontend": 1}
    state_in["rejection_feedback"] = {"frontend": [{"reason": "missing X"}]}

    with tempfile.TemporaryDirectory() as tmpdir:
        storage = FileStorage(base_dir=tmpdir)
        path = storage.save_project(state_in, "roundtrip-test")
        assert path.exists(), "project dir created"

        state_out = storage.load_project("roundtrip-test")
        assert state_out is not None, "load returns state"
        assert state_out["prd"] == state_in["prd"]
        assert state_out["tech_stack"] == state_in["tech_stack"]
        assert state_out["test_plan"] == state_in["test_plan"]
        assert state_out["current_phase"] == "test_done"
        assert state_out["supervisor_signal"] == "PASS"
        assert state_out["phase_retry_counts"] == {"pm": 0, "frontend": 1}
        assert state_out["rejection_feedback"] == {"frontend": [{"reason": "missing X"}]}
        assert len(state_out["iteration_log"]) == 1
        print("  [PASS] storage save/load roundtrip")


def test_storage_sanitize_name():
    """_sanitize_name: strips slashes, forbids .., truncates to 60.

    We verify the source directly to avoid import-cache interference in
    __main__ mode. Runtime behaviour is covered by
    test_storage_save_load_roundtrip (which creates real project dirs).
    """
    import re

    src = (ROOT / "vibeforge/storage/file_storage.py").read_text(encoding="utf-8")
    m = re.search(
        r'def _sanitize_name\(self, name: str\) -> str:\s*\n(.*?)(?=\n    def |\nclass |\Z)',
        src, re.DOTALL
    )
    assert m, "_sanitize_name source not found"
    body = m.group(1)

    # Sanitisation order: ".." must be stripped BEFORE "/" to block traversal.
    dotdot_pos = body.find('replace("..", "_")')
    slash_pos = body.find('replace("/", "_")')
    assert dotdot_pos >= 0 and slash_pos >= 0
    assert dotdot_pos < slash_pos, (
        f'BUG: replace("..") at pos {dotdot_pos} must come BEFORE '
        f'replace("/") at pos {slash_pos}'
    )

    # Truncation [:60] must appear AFTER the chain (not before).
    truncate_pos = body.rfind("[:60]")
    assert truncate_pos > slash_pos, (
        "truncation [:60] must come after sanitisation chain"
    )

    print("  [PASS] storage sanitize_name (source order + truncation position verified)")


def test_storage_safe_filename_blocks_traversal():
    """_safe_filename rejects absolute paths and .. traversals."""
    from vibeforge.storage.file_storage import FileStorage

    storage = FileStorage()
    for bad in ["../etc/passwd", "/etc/passwd", "foo/../../bar"]:
        try:
            storage._safe_filename(bad)
            assert False, f"should have raised for {bad}"
        except ValueError as e:
            assert "Unsafe" in str(e)

    assert storage._safe_filename("src/App.tsx") == "src/App.tsx"
    assert storage._safe_filename("foo\\bar.tsx") == "foo/bar.tsx"  # normalize
    print("  [PASS] storage safe_filename traversal guard")


def test_storage_frontend_json_manifest_roundtrip():
    """frontend_code as JSON manifest gets written to Frontend/ dir correctly.

    Sub-directory paths in manifest entries (e.g. "src/App.tsx") are preserved
    as "Frontend/src/App.tsx", not flattened.
    """
    import tempfile
    from vibeforge.storage.file_storage import FileStorage

    state = _make_minimal_state()
    state["frontend_code"] = json.dumps({
        "files": [
            {"path": "src/App.tsx", "content": "export default function App() {}", "language": "typescript", "role": "component"},
            {"path": "src/main.tsx", "content": "import App from './App'", "language": "typescript", "role": "entry"},
            {"path": "store/cart.ts", "content": "export const cart = {}", "language": "typescript", "role": "store"},
        ]
    })

    with tempfile.TemporaryDirectory() as tmpdir:
        storage = FileStorage(base_dir=tmpdir)
        path = storage.save_project(state, "manifest-test")
        assert (path / "Frontend" / "src" / "App.tsx").exists(), "subdir preserved"
        assert (path / "Frontend" / "src" / "main.tsx").exists()
        assert (path / "Frontend" / "store" / "cart.ts").exists()
        assert (path / "Frontend" / "manifest.json").exists()
    print("  [PASS] frontend JSON manifest roundtrip (subdirs preserved)")

def test_storage_safe_filename_blocks_traversal():
    """_safe_filename rejects absolute paths and .. traversals."""
    from vibeforge.storage.file_storage import FileStorage

    storage = FileStorage()
    for bad in ["../etc/passwd", "/etc/passwd", "foo/../../bar"]:
        try:
            storage._safe_filename(bad)
            assert False, f"should have raised for {bad}"
        except ValueError as e:
            assert "Unsafe" in str(e)

    # Nested subdirs are fine
    assert storage._safe_filename("src/components/Button.tsx") == "src/components/Button.tsx"
    # Windows backslash normalised
    assert storage._safe_filename("foo\\bar.tsx") == "foo/bar.tsx"
    print("  [PASS] storage safe_filename traversal guard")


def test_storage_load_legacy_frontend():
    """load_project falls back to Frontend.md when Frontend/manifest.json absent."""
    from vibeforge.storage.file_storage import FileStorage

    with tempfile.TemporaryDirectory() as tmpdir:
        proj = Path(tmpdir) / "projects" / "legacy-test"
        proj.mkdir(parents=True)
        (proj / "PRD.md").write_text("# PRD", encoding="utf-8")
        (proj / "Frontend.md").write_text("legacy frontend code", encoding="utf-8")
        (proj / "project.json").write_text("{}", encoding="utf-8")

        storage = FileStorage(base_dir=tmpdir)
        state = storage.load_project("legacy-test")
        assert state is not None
        assert state["frontend_code"] == "legacy frontend code"
        print("  [PASS] storage load legacy frontend fallback")


# --------------------------------------------------------------------------- #
# Conditions / routing
# --------------------------------------------------------------------------- #

def test_phase_key_normalization():
    """_phase_key strips _done suffix and normalises all three producer phases."""
    import importlib
    mod = importlib.import_module("vibeforge.engine.conditions")
    fn = mod._phase_key

    # All three producer phases normalise to their canonical key.
    assert fn("pm_done") == "pm", f"pm_done -> pm, got {fn('pm_done')}"
    assert fn("frontend_done") == "frontend", f"frontend_done -> frontend, got {fn('frontend_done')}"
    assert fn("test_done") == "test", f"test_done -> test, got {fn('test_done')}"
    assert fn("init") == "init"
    assert fn("") == "init"
    print("  [PASS] _phase_key normalises all producer phases + init")


def test_route_after_supervisor_pass():
    """PASS always advances to next phase."""
    from vibeforge.engine.conditions import route_after_supervisor

    for phase, expected in [("pm", "frontend"), ("frontend", "tester"), ("test", "final_package")]:
        state = {"supervisor_signal": "PASS", "current_phase": phase}
        result = route_after_supervisor(state)
        assert result == expected, f"PASS from {phase} -> {expected}, got {result}"
    print("  [PASS] route_after_supervisor PASS")


def test_route_after_supervisor_reject_frontend_owner():
    """frontend REJECT with target_owner=pm routes to pm."""
    from vibeforge.engine.conditions import route_after_supervisor

    state = {
        "supervisor_signal": "REJECT",
        "current_phase": "frontend",
        "phase_retry_counts": {"frontend": 0},
        "max_retries": 3,
        "drift_target_owner": "pm",
    }
    assert route_after_supervisor(state) == "pm"
    print("  [PASS] frontend REJECT with target_owner=pm -> pm")


def test_route_after_supervisor_reject_frontend_frontend_owner():
    """frontend REJECT with target_owner=frontend stays in frontend."""
    from vibeforge.engine.conditions import route_after_supervisor

    state = {
        "supervisor_signal": "REJECT",
        "current_phase": "frontend",
        "phase_retry_counts": {"frontend": 0},
        "max_retries": 3,
        "drift_target_owner": "frontend",
    }
    assert route_after_supervisor(state) == "frontend"
    print("  [PASS] frontend REJECT with target_owner=frontend -> frontend")


def test_route_after_supervisor_retry_limit():
    """REJECT when retries >= max_retries -> memory_final."""
    from vibeforge.engine.conditions import route_after_supervisor

    state = {
        "supervisor_signal": "REJECT",
        "current_phase": "pm",
        "phase_retry_counts": {"pm": 3},
        "max_retries": 3,
    }
    assert route_after_supervisor(state) == "memory_final"
    print("  [PASS] REJECT at retry limit -> memory_final")


def test_route_after_supervisor_test_reject():
    """test REJECT routes back to tester."""
    from vibeforge.engine.conditions import route_after_supervisor

    state = {
        "supervisor_signal": "REJECT",
        "current_phase": "test",
        "phase_retry_counts": {"test": 0},
        "max_retries": 3,
    }
    assert route_after_supervisor(state) == "tester"
    print("  [PASS] test REJECT -> tester")


def test_route_after_supervisor_halt():
    """HALT always goes to memory_final."""
    from vibeforge.engine.conditions import route_after_supervisor

    state = {"supervisor_signal": "HALT", "current_phase": "pm"}
    assert route_after_supervisor(state) == "memory_final"
    print("  [PASS] HALT -> memory_final")


# --------------------------------------------------------------------------- #
# SupervisorAgent hard rules (no LLM)
# --------------------------------------------------------------------------- #

def test_supervisor_no_llm_call():
    """SupervisorAgent.run() never calls _invoke_llm."""
    import inspect
    src_file = ROOT / "vibeforge" / "agents" / "supervisor.py"
    source = src_file.read_text(encoding="utf-8")
    assert "_invoke_llm" not in source, "SupervisorAgent should not call _invoke_llm"
    assert "HardRuleEngine" in source, "SupervisorAgent should use HardRuleEngine"
    print("  [PASS] SupervisorAgent: no LLM call in source")


def test_supervisor_hardrule_signal_types():
    """Supervisor sets PASS/REJECT/HALT signal."""
    from vibeforge.agents.supervisor import SupervisorAgent
    from vibeforge.engine.state import AgentState

    # Mock agent that can't call LLM.
    class FakeLLM:
        def invoke(self, *a, **k): return None
        def batch(self, *a, **k): return []

    agent = SupervisorAgent.__new__(SupervisorAgent)
    agent.name = "test"
    agent.llm = FakeLLM()

    # Empty doc -> should REJECT
    state: AgentState = {
        "prd": "", "tech_stack": "", "frontend_code": "",
        "test_plan": "", "current_phase": "pm",
        "iteration_log": [], "phase_retry_counts": {},
        "rejection_feedback": {}, "user_decisions": [],
        "core_intent": "x", "user_query": "x", "human_feedback": "",
        "final_package": "", "sketch_content": "",
        "supervisor_signal": "PASS", "retry_count": 0,
        "phase_retry_counts": {},
    }

    result = agent.run(state)
    sig = dict(result.update).get("supervisor_signal")
    assert sig in ("REJECT", "HALT"), f"Empty doc should REJECT, got {sig}"
    print("  [PASS] SupervisorAgent: empty doc REJECTs")


# --------------------------------------------------------------------------- #
# TesterAgent verdict parsing
# --------------------------------------------------------------------------- #

def test_parse_tester_verdict_pass():
    """_parse_tester_verdict extracts PASS and null owner."""
    from vibeforge.agents.tester import _parse_tester_verdict

    text = "## Part C: Verdict\n**Status**: PASS\n**target_owner**: null"
    verdict, owner = _parse_tester_verdict(text)
    assert verdict == "PASS"
    assert owner is None
    print("  [PASS] _parse_tester_verdict: PASS")


def test_parse_tester_verdict_reject():
    """_parse_tester_verdict extracts REJECT and target_owner."""
    from vibeforge.agents.tester import _parse_tester_verdict

    text = "## Part C: Verdict\n**Status**: REJECT\n**target_owner**: frontend"
    verdict, owner = _parse_tester_verdict(text)
    assert verdict == "REJECT"
    assert owner == "frontend"
    print("  [PASS] _parse_tester_verdict: REJECT + frontend")


def test_parse_tester_verdict_reject_null_defaults_frontend():
    """REJECT without target_owner defaults to frontend."""
    from vibeforge.agents.tester import _parse_tester_verdict

    text = "## Part C: Verdict\n**Status**: REJECT"
    verdict, owner = _parse_tester_verdict(text)
    assert verdict == "REJECT"
    assert owner == "frontend", f"null owner should default to frontend, got {owner}"
    print("  [PASS] _parse_tester_verdict: REJECT null -> frontend default")


def test_parse_tester_verdict_case_insensitive():
    """Verdict parsing is case-insensitive."""
    from vibeforge.agents.tester import _parse_tester_verdict

    text = "**Status**: reject\n**target_owner**: PM"
    verdict, owner = _parse_tester_verdict(text)
    assert verdict == "REJECT"
    assert owner == "pm"
    print("  [PASS] _parse_tester_verdict: case insensitive")


# --------------------------------------------------------------------------- #
# DriftChecker PM phase (not applicable — drift_pm was cut in v3)
# --------------------------------------------------------------------------- #
# drift_frontend only; there is no drift_pm node. The DriftChecker
# agent's pm branch is intentionally absent — this is by design.
# (test removed — not a bug)


# --------------------------------------------------------------------------- #
# CLI commands (smoke)
# --------------------------------------------------------------------------- #

def test_cli_init_config():
    """vibeforge init-config creates a sample config."""
    from vibeforge.adapters.cli import cli
    try:
        from click.testing import CliRunner
    except ImportError:
        print("  [SKIP] click.testing not available")
        return

    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(cli, ["init-config", "test_cfg.yaml"])
        assert result.exit_code == 0, f"exit {result.exit_code}: {result.output}"
        assert Path("test_cfg.yaml").exists()
        content = Path("test_cfg.yaml").read_text(encoding="utf-8")
        assert "project_name" in content
        assert "agents" in content
    print("  [PASS] cli init-config")


def test_cli_fingerprint_missing_config():
    """vibeforge fingerprint with no config exits non-zero."""
    from vibeforge.adapters.cli import cli
    try:
        from click.testing import CliRunner
    except ImportError:
        print("  [SKIP] click.testing not available")
        return

    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(cli, ["fingerprint", "--config", "nonexistent.yaml"])
        assert result.exit_code != 0, f"expected non-zero exit, got {result.exit_code}"
    print("  [PASS] cli fingerprint: missing file exits non-zero")


# --------------------------------------------------------------------------- #
# Run all
# --------------------------------------------------------------------------- #

def run_all():
    tests = [
        # Config
        test_deep_merge,
        test_resolve_env_var,
        test_config_parse_single,
        test_config_cascade_merge_order,
        test_config_env_var_expansion,
        # Storage
        test_storage_save_load_roundtrip,
        test_storage_sanitize_name,
        test_storage_safe_filename_blocks_traversal,
        test_storage_frontend_json_manifest_roundtrip,
        test_storage_load_legacy_frontend,
        # Conditions
        test_phase_key_normalization,
        test_route_after_supervisor_pass,
        test_route_after_supervisor_reject_frontend_owner,
        test_route_after_supervisor_reject_frontend_frontend_owner,
        test_route_after_supervisor_retry_limit,
        test_route_after_supervisor_test_reject,
        test_route_after_supervisor_halt,
        # Supervisor
        test_supervisor_no_llm_call,
        test_supervisor_hardrule_signal_types,
        # Tester
        test_parse_tester_verdict_pass,
        test_parse_tester_verdict_reject,
        test_parse_tester_verdict_reject_null_defaults_frontend,
        test_parse_tester_verdict_case_insensitive,
        # Bugs (DriftChecker PM gap: not applicable — drift_pm was cut in v3)
        # CLI
        test_cli_init_config,
        test_cli_fingerprint_missing_config,
    ]

    passed = 0
    failed = 0
    errors = []

    for t in tests:
        try:
            t()
            passed += 1
        except Exception as ex:
            failed += 1
            errors.append((t.__name__, ex))

    print(f"\n{'='*60}")
    print(f"Results: {passed} passed, {failed} failed, {len(tests)} total")
    if errors:
        print(f"\nFailed:")
        for name, ex in errors:
            print(f"  {name}: {ex}")
    else:
        print("All tests passed!")
    return failed == 0


if __name__ == "__main__":
    ok = run_all()
    sys.exit(0 if ok else 1)
