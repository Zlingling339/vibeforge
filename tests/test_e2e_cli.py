"""
Edge-to-edge integration test — drives the full CLI runner.

Unlike ``test_e2e_mock.py`` which calls ``app.stream()`` directly, this
test invokes the actual Click command via ``CliRunner.invoke(...)``
so the entire stack is exercised:

    CLI arg parsing  ->  Config loading  ->  Workflow compile
    ->  Stream + auto-confirm interrupts  ->  FileStorage.save_project
    ->  Files on disk (PRD.md, TechStack.md, Frontend.md, TestPlan.md,
        Sketch.md, IterationLog.md, FinalPackage.md, project.json)

Run:  python tests/test_e2e_cli.py
"""

from __future__ import annotations

import sys
import traceback
import shutil
from pathlib import Path

# ── Mock LLM (deterministic, no network) ────────────────────────────────────


class _Resp:
    def __init__(self, content: str):
        self.content = content


class MockLLM:
    """Deterministic stand-in for a real ChatModel.

    Returns a structured JSON for supervisor/drift and a Markdown blob
    for document-generating agents so the workflow can complete end to end.
    """

    def invoke(self, messages, **kwargs):
        sys_msg = next((m.content for m in messages if hasattr(m, "content")), "")
        if isinstance(sys_msg, list):
            sys_msg = " ".join(str(p) for p in sys_msg)

        if "Drift Checker" in sys_msg or "drift" in sys_msg.lower():
            return _Resp('{"status":"PASS","drift_score":0.05,"issues":[],"recommendation":""}')
        if "Quality Supervisor" in sys_msg:
            return _Resp('{"status":"PASS","checks":[],"instruction":""}')
        if "Sketchpad" in sys_msg:
            return _Resp("Core Intent: Hello World Web Page\nKey Features: simple HTML page")
        if "Product Manager" in sys_msg or "PRD" in sys_msg:
            return _Resp("# Product Requirements Document\n\n## Overview\nA hello world page.")
        if "Architect" in sys_msg:
            return _Resp("# Technical Stack & Architecture\n\n## Stack\n- HTML/CSS/JS")
        if "Frontend Developer" in sys_msg:
            return _Resp("```html\n<!DOCTYPE html><html><body><h1>Hello World</h1></body></html>\n```")
        if "QA Engineer" in sys_msg or "Test Plan" in sys_msg:
            return _Resp("# Test Plan\n\n## TC-1\nLoad page, verify h1 text equals 'Hello World'.")
        return _Resp("OK")


# ── Install patches before importing CLI ────────────────────────────────────

import vibeforge.providers.router as _router

_ORIG_CREATE = _router.create_llm
_ORIG_GET_LLM = _router.LLMRouter.get_llm

_router.create_llm = lambda cfg, providers: MockLLM()
_router.LLMRouter.get_llm = lambda self, cfg: MockLLM()

# Avoid disk write to default ".vibeforge/memory"
import vibeforge.agents.memory as _mem
_mem.MemoryAgent.save_run = lambda self, state: None


# ── Run ─────────────────────────────────────────────────────────────────────


def main():
    try:
        from click.testing import CliRunner
        from vibeforge.adapters.cli import cli
        from vibeforge.config import Config
    except Exception:
        traceback.print_exc()
        sys.exit(1)

    runner = CliRunner()

    # Use a temporary output directory so we don't clobber real output/
    with runner.isolated_filesystem() as tmp:
        tmp_path = Path(tmp)
        cfg_path = tmp_path / "vibeforge.yaml"
        cfg_path.write_text(
            "project_name: cli_e2e\n"
            "agents:\n"
            "  pm:           {model: gpt-4o, provider: openai, temperature: 0.4}\n"
            "  architect:    {model: gpt-4o, provider: openai, temperature: 0.4}\n"
            "  frontend:     {model: gpt-4o, provider: openai, temperature: 0.4}\n"
            "  tester:       {model: gpt-4o, provider: openai, temperature: 0.4}\n"
            "  supervisor:   {model: gpt-4o, provider: openai, temperature: 0.4}\n"
            "  drift_checker:\n"
            "    model: gpt-4o\n"
            "    provider: openai\n"
            "    temperature: 0.4\n"
            "  sketchpad:    {model: gpt-4o, provider: openai, temperature: 0.4}\n"
            "  memory:       {model: gpt-4o, provider: openai, temperature: 0.4}\n"
            "providers:\n"
            "  openai: {api_key: mock}\n",
            encoding="utf-8",
        )

        out_dir = tmp_path / "out"
        out_dir.mkdir()

        print("> Invoking: vibeforge run 'Hello World Web Page' -c ... -o ... -y")
        result = runner.invoke(
            cli,
            [
                "run", "Hello World Web Page",
                "-c", str(cfg_path),
                "-o", str(out_dir),
                "-y",
            ],
            catch_exceptions=False,
        )

        print(f"> Exit code: {result.exit_code}")
        if result.output:
            print(f"> Stdout (first 400 chars):\n{result.output[:400]}")

        if result.exit_code != 0:
            print("[FAIL] CLI exited non-zero")
            if result.exception:
                traceback.print_exception(type(result.exception), result.exception, result.exception.__traceback__)
            sys.exit(1)

        # ── Verify the project was actually saved to disk ────────────────
        project_dir = out_dir / "projects" / "Hello_World_Web_Page"
        print(f"\n> Looking for project dir: {project_dir}")
        print(f">   exists: {project_dir.exists()}")
        if project_dir.exists():
            print("> Files on disk:")
            for f in sorted(project_dir.iterdir()):
                size = f.stat().st_size
                print(f"    - {f.name}  ({size} bytes)")

        expected = ["PRD.md", "TechStack.md", "TestPlan.md",
                    "Frontend.md", "Sketch.md", "FinalPackage.md",
                    "IterationLog.md", "project.json"]
        missing = [name for name in expected if not (project_dir / name).exists()]

        print("\n> Verification:")
        if missing:
            print(f"  [FAIL] Missing files: {missing}")
            sys.exit(1)
        else:
            print(f"  [OK] All {len(expected)} expected files present")

        # Spot-check one file's content to prove it's not empty.
        prd = (project_dir / "PRD.md").read_text(encoding="utf-8")
        fe = (project_dir / "Frontend.md").read_text(encoding="utf-8")
        pkg = (project_dir / "FinalPackage.md").read_text(encoding="utf-8")
        assert "Product Requirements" in prd, "PRD content unexpected"
        assert "Hello World" in fe or "<h1>" in fe, "Frontend content unexpected"
        assert "VibeForge Delivery Package" in pkg, "FinalPackage missing"

        print("  [OK] PRD / Frontend / FinalPackage contents look right")

        # Verify project.json reflects saved state.
        import json
        meta = json.loads((project_dir / "project.json").read_text(encoding="utf-8"))
        print(f"  [OK] project.json: phase={meta.get('current_phase')!r} signal={meta.get('supervisor_signal')!r}")
        assert meta.get("supervisor_signal") in {"PASS", "REJECT", "HALT"}

        # Verify list-projects picks it up. The default base_dir for list-projects
        # is "output/" so we set CWD to tmp_path to scope the listing.
        list_result = runner.invoke(cli, ["list-projects", "-o", str(out_dir)])
        assert "Hello_World_Web_Page" in list_result.output, (
            f"list-projects output was: {list_result.output!r}"
        )
        print(f"  [OK] list-projects finds the saved project")

        print("\n  [PASS] Edge-to-edge CLI test green.")


if __name__ == "__main__":
    main()