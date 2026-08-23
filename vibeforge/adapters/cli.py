"""CLI adapter for VibeForge.

BUG-005 fix (legacy): this module used to start a workflow and never
resume it when the human-confirm nodes called ``interrupt``. Those
nodes have been removed in favour of an automatic workflow, but the
interrupt detection / resume / loop logic is preserved as a safety net
so ad-hoc workflows that still emit interrupts keep working.

The flow is wrapped in a try/except so any unhandled interruption
logs the current state to disk for offline inspection.
"""

import logging
import re
import sys
from typing import Any, Dict, Optional

import click
from langgraph.types import Command

from vibeforge.config import (
    load_config_cascade,
    load_config,
    print_config_fingerprint,
)
from vibeforge.engine.graph import create_workflow
from vibeforge.engine.state import AgentState
from vibeforge.storage.file_storage import FileStorage
from vibeforge.adapters._interrupt import extract_interrupt_payload as _extract_interrupt_payload


# Sentinel values used in resume payloads. Kept here so the CLI is
# self-contained even when the graph no longer needs them.
CONFIRM_YES = "yes"
CONFIRM_ABORT = "abort"


logger = logging.getLogger("vibeforge.cli")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _slugify(name: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")
    if not slug:
        slug = "vibeforge_project"
    return slug[:max_len]


def _build_initial_state(query: str, human_feedback: str = "") -> AgentState:
    return {
        "prd": "",
        "tech_stack": "",
        "frontend_code": "",
        "frontend_file_count": 0,
        "test_plan": "",
        "iteration_log": [],
        "current_phase": "init",
        "supervisor_signal": "PASS",
        "retry_count": 0,
        "phase_retry_counts": {},
        "rejection_feedback": {},
        "user_decisions": [],
        "core_intent": "",
        "user_query": query,
        "human_feedback": human_feedback,
        "final_package": "",
        "sketch_content": "",
    }


def _format_interrupt_for_display(payload: Dict[str, Any]) -> str:
    """Render the human-readable track of a dual-track interrupt payload.

    Always works: falls back to legacy fields if ``machine_payload`` is absent.
    """
    interrupt_type = payload.get("type", "interrupt")
    message = payload.get("message", "Continue?")
    bar = "=" * 60
    lines = [f"\n{bar}", f"[{interrupt_type.upper()}]", message]

    machine = payload.get("machine_payload") or {}
    options = machine.get("available_options") or []
    if options:
        lines.append("")
        lines.append("Options:")
        for opt in options:
            key = opt.get("key", "")
            label = opt.get("label", key)
            desc = opt.get("description", "")
            lines.append(f"  - {key:10s} {label}" + (f"  ({desc})" if desc else ""))

    ctx = machine.get("context") or {}
    if ctx:
        # Show a compact, line-per-key rendering of small contexts.
        compact_keys = ("current_phase", "supervisor_signal", "doc_sizes",
                        "sketch_chars", "core_intent_chars",
                        "prd_chars", "tech_stack_chars")
        shown = {k: v for k, v in ctx.items() if k in compact_keys}
        if shown:
            lines.append("")
            lines.append("Context:")
            for k, v in shown.items():
                lines.append(f"  {k}: {v}")

    lines.append(bar)
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Workflow runner
# --------------------------------------------------------------------------- #


def _run_workflow_until_done(
    app: Any,
    initial_state: AgentState,
    thread_id: str,
    auto_confirm: bool,
) -> Optional[Dict[str, Any]]:
    """Drive a workflow to completion, prompting for any interrupt.

    Returns the final state dict if the workflow terminates normally,
    or ``None`` if the user aborted.
    """
    config = {"configurable": {"thread_id": thread_id}}
    current_input: Any = initial_state

    # Cap to avoid runaway loops (e.g. supervisor keeps REJECTing despite
    # per-phase retry limits). Each iteration is one "pass" through the
    # graph from the current input to the next interrupt or END.
    max_passes = 50
    passes = 0

    while passes < max_passes:
        passes += 1
        interrupt_payload: Optional[Dict[str, Any]] = None

        for event in app.stream(current_input, config=config):
            # Handle interrupt events.
            payload = _extract_interrupt_payload(event)
            if payload is not None:
                interrupt_payload = payload
                # Drain the rest of the stream so we don't process stale
                # events after we've decided to resume.
                continue

            # Display progress.
            if isinstance(event, dict):
                for node_name, value in event.items():
                    if node_name == "__interrupt__":
                        continue
                    if isinstance(value, dict) and "current_phase" in value:
                        click.echo(f"[{node_name}] -> {value['current_phase']}")
                        if value.get("supervisor_signal"):
                            click.echo(
                                f"   supervisor_signal: {value['supervisor_signal']}"
                            )

        if interrupt_payload is None:
            # No more interrupts -> workflow finished.
            snapshot = app.get_state(config)
            return dict(snapshot.values) if snapshot and getattr(snapshot, "values", None) else None

        # Prompt user for the interrupt.
        click.echo(_format_interrupt_for_display(interrupt_payload))

        if auto_confirm:
            decision = CONFIRM_YES
            click.echo("(auto-confirm) -> 'yes'")
        else:
            decision = click.prompt(
                "yes / abort / feedback",
                default=CONFIRM_YES,
            ).strip()

        # The next stream call must use Command(resume=...) so LangGraph
        # delivers this value back to the pending interrupt() call.
        current_input = Command(resume=decision)

    click.echo(f"Aborting: workflow exceeded {max_passes} interrupt passes.", err=True)
    return None


# --------------------------------------------------------------------------- #
# Click commands
# --------------------------------------------------------------------------- #


@click.group()
@click.version_option(version="0.2.0")
@click.option(
    "--verbose", "-v",
    is_flag=True,
    help="Enable debug logging",
)
def cli(verbose: bool):
    """VibeForge — multi-agent collaboration framework."""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )


@cli.command()
@click.argument("query")
@click.option(
    "--config", "-c",
    type=click.Path(exists=True),
    default=None,
    help="Path to a single config file. Default: cascade (vibeforge.yaml + vibeforge.local.yaml + ~/.vibeforge/config.yaml)",
)
@click.option(
    "--output", "-o",
    type=click.Path(),
    default="output",
    help="Output directory for generated files",
)
@click.option(
    "--auto-confirm", "-y",
    is_flag=True,
    help="Automatically confirm all prompts (use default 'yes' response)",
)
@click.option(
    "--project-name", "-p",
    type=str,
    default=None,
    help="Project name (used for output subdirectory). Defaults to a slug of the query.",
)
@click.option(
    "--feedback", "-f",
    type=str,
    default="",
    help="Inject free-form human feedback into the initial state",
)
@click.option(
    "--no-fingerprint",
    is_flag=True,
    help="Suppress the config fingerprint on startup",
)
def run(query: str, config: Optional[str], output: str, auto_confirm: bool,
        project_name: Optional[str], feedback: str, no_fingerprint: bool):
    """Run the VibeForge workflow with a project idea."""

    # Configuration ----------------------------------------------------- #
    try:
        if config:
            cfg = load_config(config)
            cfg._loaded_paths = [config]
        else:
            cfg = load_config_cascade(require_at_least_one=False)
            if not cfg._loaded_paths:
                click.echo(
                    "Error: no vibeforge.yaml / vibeforge.local.yaml / ~/.vibeforge/config.yaml found.",
                    err=True,
                )
                click.echo("Run 'vibeforge init-config' to scaffold one.", err=True)
                sys.exit(1)
    except Exception as e:
        click.echo(f"Error loading configuration: {e}", err=True)
        sys.exit(1)

    if not no_fingerprint:
        print_config_fingerprint(cfg)

    click.echo("Starting VibeForge workflow...")
    click.echo(f"Project: {cfg.project_name}")
    click.echo(f"Query: {query}")
    if feedback:
        click.echo(f"Feedback: {feedback}")
    click.echo("-" * 50)

    # Workflow ---------------------------------------------------------- #
    try:
        app = create_workflow(cfg.agents, cfg.providers)
    except Exception as e:
        click.echo(f"Error creating workflow: {e}", err=True)
        sys.exit(1)

    initial_state = _build_initial_state(query, human_feedback=feedback)
    project_slug = _slugify(project_name or query)
    thread_id = f"cli_{project_slug}"

    final_state = _run_workflow_until_done(
        app,
        initial_state,
        thread_id=thread_id,
        auto_confirm=auto_confirm,
    )

    # Persist ----------------------------------------------------------- #
    if final_state is None:
        click.echo("Workflow did not reach a terminal state; nothing to save.", err=True)
        sys.exit(1)

    storage = FileStorage(output)
    try:
        path = storage.save_project(final_state, project_slug)
    except Exception as e:
        click.echo(f"Error saving project: {e}", err=True)
        sys.exit(1)

    click.echo("-" * 50)
    click.echo(f"Workflow completed. Saved to: {path}")
    click.echo("Use 'vibeforge status <project>' or 'vibeforge list-projects' to inspect.")


@cli.command()
@click.option(
    "--config", "-c",
    type=click.Path(exists=True),
    default=None,
    help="Config file or path (default: cascade)",
)
@click.option(
    "--no-env",
    is_flag=True,
    help="Skip .env loading (debug only)",
)
def fingerprint(config: Optional[str], no_env: bool):
    """Print which config files were loaded and a fingerprint of each provider (no secrets)."""
    if not no_env:
        # Re-run the early .env loader for standalone use.
        try:
            from dotenv import load_dotenv
            for p in [Path.cwd() / ".env",
                      Path.home() / ".vibeforge" / ".env"]:
                if p.exists():
                    load_dotenv(p, override=False)
                    break
        except ImportError:
            pass

    if config:
        cfg = load_config(config)
        cfg._loaded_paths = [config]
    else:
        try:
            cfg = load_config_cascade(require_at_least_one=False)
        except Exception as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)

    if not cfg._loaded_paths:
        click.echo("No config files found.", err=True)
        sys.exit(1)

    print_config_fingerprint(cfg)


@cli.command()
@click.argument("project_name")
@click.option(
    "--output", "-o",
    type=click.Path(),
    default="output",
    help="Output directory",
)
def status(project_name: str, output: str):
    """Check the status of a project."""
    storage = FileStorage(output)
    projects = storage.list_projects()

    if project_name not in projects:
        click.echo(f"Project '{project_name}' not found.")
        click.echo("Available projects:")
        for p in projects:
            click.echo(f"  - {p}")
        return

    state = storage.load_project(project_name)
    if not state:
        click.echo(f"Failed to load project '{project_name}'")
        return

    click.echo(f"Project: {project_name}")
    click.echo(f"Core Intent: {state.get('core_intent', 'N/A')[:100]}")
    click.echo(f"Phase: {state.get('current_phase', 'N/A')}")
    click.echo(f"PRD: {'✓' if state.get('prd') else '✗'}")
    click.echo(f"Tech Stack: {'✓' if state.get('tech_stack') else '✗'}")
    click.echo(f"Frontend: {'✓' if state.get('frontend_code') else '✗'}")
    click.echo(f"Test Plan: {'✓' if state.get('test_plan') else '✗'}")
    click.echo(f"Iterations: {len(state.get('iteration_log', []))}")


@cli.command("list-projects")
@click.option(
    "--output", "-o",
    type=click.Path(),
    default="output",
    help="Output directory to scan for saved projects (defaults to 'output')",
)
def list_projects(output: str):
    """List all saved projects."""
    storage = FileStorage(output)
    projects = storage.list_projects()
    if not projects:
        click.echo(f"No projects found under '{output}/projects'.")
        click.echo("Run 'vibeforge run <query>' to start a new project.")
        return
    click.echo(f"Saved projects (in {output}/projects):")
    for p in projects:
        click.echo(f"  - {p}")


@cli.command("init-config")
@click.argument("config_path", type=click.Path(), default="vibeforge.yaml")
def init_config(config_path: str):
    """Create a sample configuration file."""
    if __import__("pathlib").Path(config_path).exists():
        if not click.confirm(f"Configuration file '{config_path}' already exists. Overwrite?"):
            return

    sample_config = '''project_name: "My Project"

agents:
  pm:
    model: gpt-4o
    provider: openai
    temperature: 0.4
  architect:
    model: claude-sonnet
    provider: anthropic
  frontend:
    model: gpt-4o-mini
    provider: openai
  tester:
    model: gpt-4o-mini
    provider: openai
  supervisor:
    model: gpt-4o
    provider: openai
  drift_checker:
    model: gpt-4o-mini
    provider: openai

providers:
  openai:
    api_key: ${OPENAI_API_KEY}
  anthropic:
    api_key: ${ANTHROPIC_API_KEY}
'''
    with open(config_path, "w", encoding="utf-8") as f:
        f.write(sample_config)

    click.echo(f"Sample configuration created: {config_path}")
    click.echo("Please edit the file and set your API keys.")


if __name__ == "__main__":
    cli()