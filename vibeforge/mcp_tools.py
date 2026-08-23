"""MCP tool implementations for VibeForge.

These functions are pure logic — they don't import any MCP-specific
modules, so they can be unit-tested directly. The MCP server module
(``mcp_server.py``) is responsible for wiring them up to the actual
``mcp.server.Server`` instance.

BUG-006 / BUG-018 fix:

  * ``run_vibeforge_tool`` now properly detects ``__interrupt__`` events
    from LangGraph's ``astream`` (the previous code checked for a
    non-existent ``"interrupt"`` event key).
  * ``continue_workflow_tool`` is no longer a stub: it forwards the
    user's feedback to the cached workflow using ``Command(resume=...)``.
  * Compiled workflow instances are cached per ``(config_path, thread_id)``
    so a checkpoint resumed by a follow-up call still hits the same
    in-memory store.
"""

import asyncio
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from langgraph.types import Command

from vibeforge.config import load_config, load_config_cascade
from vibeforge.engine.graph import create_workflow
from vibeforge.engine.state import AgentState
from vibeforge.providers.router import LLMRouter
from vibeforge.storage.file_storage import FileStorage
from vibeforge.adapters._interrupt import extract_interrupt_payload as _extract_interrupt_payload


logger = logging.getLogger("vibeforge.mcp")


# Environment variable to disable hot-reload detection (useful for tests).
HOT_RELOAD_ENV = "VIBEFORGE_MCP_NO_HOT_RELOAD"


# --------------------------------------------------------------------- #
# Cache: (config_path, thread_id) -> entry
# --------------------------------------------------------------------- #
_RUN_CACHE: Dict[str, Dict[str, Any]] = {}


def _cache_key(config_path: str, thread_id: str) -> str:
    return f"{config_path}::{thread_id}"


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


def _resolve_config_path(path: str | Path = "vibeforge.yaml") -> Path:
    """Pick the most specific yaml in priority order.

    Resolution order:
      1. If an explicit non-default path was given, use it as-is.
      2. If the default name ``vibeforge.yaml`` was requested, prefer a
         sibling ``vibeforge.local.yaml`` (per-developer override) when
         present, otherwise fall back to the default file.
      3. Otherwise return the requested path; ``load_config`` raises if
         it really is missing.
    """
    p = Path(path)
    default_stem = "vibeforge"
    is_default = p.name == f"{default_stem}.yaml"

    if is_default:
        local = p.with_name(f"{default_stem}.local.yaml")
        if local.exists():
            return local.resolve()
        if p.exists():
            return p.resolve()
    else:
        if p.exists():
            return p.resolve()

    return p.resolve()  # let load_config raise FileNotFoundError downstream


# --------------------------------------------------------------------- #
# Hot-reload detection (Task 9)
# --------------------------------------------------------------------- #


def _collect_watched_files(resolved_config: Path) -> Set[Path]:
    """Return every file we should watch for changes.

    Includes the resolved config plus all cascade partners (so editing
    vibeforge.local.yaml also triggers a reload) plus all .py files under
    vibeforge/agents/ (prompt edits should also reload).
    """
    watched: Set[Path] = set()
    if resolved_config.exists():
        watched.add(resolved_config.resolve())
        # Also pick up local override if it sits next to the shared file.
        local = resolved_config.with_name("vibeforge.local.yaml").resolve()
        if local.exists():
            watched.add(local)

    # Watch the agents/ package so prompt edits invalidate the cache.
    try:
        from vibeforge.agents import __file__ as agents_init
        agents_dir = Path(agents_init).resolve().parent
        for py in agents_dir.rglob("*.py"):
            watched.add(py)
    except Exception:  # pragma: no cover — defensive
        pass

    return watched


def _signature(paths: Set[Path]) -> Tuple[Tuple[str, float], ...]:
    """Compact (path, mtime) tuple — fast to compare, no content read."""
    sig = []
    for p in sorted(paths):
        try:
            m = p.stat().st_mtime
        except OSError:
            continue
        sig.append((str(p), m))
    return tuple(sig)


def _maybe_reload(config_path: str, resolved: Path) -> None:
    """Drop the cached workflow + router if any watched file has changed.

    Uses (path, mtime) signature comparison — never reads file content.
    Hot-reload can be disabled by setting ``VIBEFORGE_MCP_NO_HOT_RELOAD=1``.
    """
    if os.environ.get(HOT_RELOAD_ENV) == "1":
        return

    cache_by_config = _RUN_CACHE.get(config_path)
    if not cache_by_config:
        return

    watched = _collect_watched_files(resolved)
    new_sig = _signature(watched)
    old_sig = cache_by_config.get("watched_sig")
    if old_sig is None:
        cache_by_config["watched_sig"] = new_sig
        return
    if new_sig != old_sig:
        logger.info(
            "Hot-reload: watched files changed for %s, dropping cached workflow.",
            config_path,
        )
        # Close the sqlite connection if there is one.
        saver = cache_by_config.get("saver")
        if saver is not None and hasattr(saver, "close"):
            try:
                saver.close()
            except Exception:
                pass
        cache_by_config.pop("app", None)
        cache_by_config.pop("router", None)
        cache_by_config.pop("saver", None)
        cache_by_config["watched_sig"] = new_sig


def _get_or_create_workflow(config_path: str):
    """Build (or reuse) a compiled workflow for the given config.

    BUG-021 fix: also caches a per-config ``LLMRouter`` so repeated tool
    calls don't re-instantiate every LLM. The router is shared by all
    workflow builds within a single MCP session lifetime.

    Task 9: before returning the cached app, check whether any watched
    file has changed on disk. If yes, drop the cache and rebuild.
    """
    resolved = _resolve_config_path(config_path)

    # Cheap mtime check before doing any yaml parsing.
    _maybe_reload(config_path, resolved)

    cache_by_config = _RUN_CACHE.setdefault(config_path, {})
    app = cache_by_config.get("app")
    if app is None:
        cfg = load_config(resolved)
        router = LLMRouter(cfg.providers)
        from vibeforge.engine.checkpointer import make_sqlite_saver
        saver = make_sqlite_saver()  # default .vibeforge/checkpoints.sqlite
        app = create_workflow(cfg.agents, cfg.providers, llm_router=router, checkpointer=saver)
        cache_by_config["app"] = app
        cache_by_config["router"] = router
        cache_by_config["saver"] = saver
        cache_by_config["watched_sig"] = _signature(_collect_watched_files(resolved))
    return app


def _find_thread_entry(thread_id: str):
    """Look up the workflow app for a thread_id across all configs."""
    for config_path, cache in _RUN_CACHE.items():
        if thread_id in cache and "app" in cache:
            return config_path, cache["app"]
    return None, None


def _format_interrupt_message(payload: Dict[str, Any]) -> str:
    interrupt_type = payload.get("type", "interrupt")
    message = payload.get("message", "Continue?")
    return (
        f"📋 **Confirmation Required** ({interrupt_type})\n\n"
        f"{message}\n\n"
        f"Use `continue_workflow` with thread_id and your response to resume."
    )


# --------------------------------------------------------------------- #
# Streaming helpers
# --------------------------------------------------------------------- #


async def _stream_until_interrupt_or_end(
    app: Any,
    initial_input: Any,
    config: Dict[str, Any],
    max_passes: int = 50,
) -> tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Drive the workflow until either an interrupt fires or it terminates.

    Returns:
        (interrupt_payload, progress_messages)
        * interrupt_payload is None if the workflow terminated.
        * progress_messages is a list of {phase: ...} dicts emitted
          by individual nodes.
    """
    progress: List[Dict[str, Any]] = []
    interrupt_payload: Optional[Dict[str, Any]] = None

    for _ in range(max_passes):
        interrupt_payload = None
        async for event in app.astream(initial_input, config=config):
            payload = _extract_interrupt_payload(event)
            if payload is not None:
                interrupt_payload = payload
                break

            if isinstance(event, dict):
                for key, value in event.items():
                    if key == "__interrupt__":
                        continue
                    if isinstance(value, dict) and "current_phase" in value:
                        progress.append({
                            "phase": value.get("current_phase", ""),
                            "signal": value.get("supervisor_signal"),
                        })
        if interrupt_payload is not None:
            return interrupt_payload, progress
        # No interrupt on this pass -> workflow finished.
        return None, progress

    raise RuntimeError(f"Workflow exceeded {max_passes} interrupt passes")


def _progress_to_text_content(progress: List[Dict[str, Any]]) -> List[Any]:
    """Convert progress dicts to display-friendly output messages."""
    try:
        from mcp.types import TextContent
    except ImportError:
        # Fallback when running tests without mcp installed.
        TextContent = None  # type: ignore[assignment]

    messages = []
    for entry in progress:
        text = f"⏳ Phase: {entry['phase']}"
        if entry.get("signal"):
            text += f"\n   supervisor_signal: {entry['signal']}"
        if TextContent is not None:
            messages.append(TextContent(type="text", text=text))
        else:
            messages.append({"type": "text", "text": text})
    return messages


def _text(text: str) -> Any:
    """Construct a TextContent (or plain dict fallback) for tests."""
    try:
        from mcp.types import TextContent
        return TextContent(type="text", text=text)
    except ImportError:
        return {"type": "text", "text": text}


# --------------------------------------------------------------------- #
# Tool implementations (pure logic, easy to unit test)
# --------------------------------------------------------------------- #


async def run_vibeforge_tool(arguments: dict) -> List[Any]:
    """Implementation of the ``run_vibeforge`` MCP tool."""
    query = arguments.get("query", "")
    config_path = arguments.get("config_path", "vibeforge.yaml")
    project_name = arguments.get("project_name", "new_project")
    human_feedback = arguments.get("human_feedback", "")

    try:
        app = _get_or_create_workflow(config_path)
    except FileNotFoundError as e:
        return [_text(
            f"Error: Configuration file not found. "
            f"Path searched: '{e.filename or config_path}'. "
            "Please create a vibeforge.yaml file or check the path."
        )]
    except Exception as e:
        return [_text(f"Error creating workflow: {e}")]

    thread_id = f"mcp_{project_name}"
    cache_entry = _RUN_CACHE.setdefault(config_path, {})
    cache_entry[thread_id] = {
        "project_name": project_name,
        "config_path": config_path,
    }

    initial_state = _build_initial_state(query, human_feedback=human_feedback)
    config = {"configurable": {"thread_id": thread_id}}

    try:
        interrupt_payload, progress = await _stream_until_interrupt_or_end(
            app, initial_state, config,
        )
    except Exception as e:
        logger.exception("run_vibeforge failed")
        return [_text(f"Workflow error: {e}")]

    messages: List[Any] = list(_progress_to_text_content(progress))

    if interrupt_payload is not None:
        messages.append(_text(_format_interrupt_message(interrupt_payload)))
        messages.append(_text(f"⏸️ Paused. thread_id: `{thread_id}`"))
        return messages

    # Workflow completed -> save final state.
    save_ok = False
    try:
        snapshot = app.get_state(config)
        if snapshot and getattr(snapshot, "values", None):
            final_state = dict(snapshot.values)
            if final_state:
                storage = FileStorage()
                storage.save_project(final_state, project_name)
                messages.append(_text(f"✅ Project '{project_name}' saved successfully!"))
                save_ok = True
    except Exception as e:
        messages.append(_text(f"⚠️ Could not save final state: {e}"))

    if not save_ok and not any("⚠️" in (m.text if hasattr(m, "text") else str(m)) for m in messages):
        messages.append(_text("(Note: no persisted state to save — workflow may have ended early.)"))

    return messages if messages else [_text("Workflow completed with no output.")]


async def continue_workflow_tool(arguments: dict) -> List[Any]:
    """Implementation of the ``continue_workflow`` MCP tool."""
    thread_id = arguments.get("thread_id", "")
    feedback = arguments.get("feedback", "yes")

    if not thread_id:
        return [_text("Error: thread_id is required.")]

    _, app = _find_thread_entry(thread_id)
    if app is None:
        return [_text(
            f"No active workflow for thread_id `{thread_id}`. The MCP session "
            f"may have restarted, which drops the in-memory checkpoint. "
            f"Please re-run `run_vibeforge` with your refined query."
        )]

    config = {"configurable": {"thread_id": thread_id}}
    try:
        interrupt_payload, progress = await _stream_until_interrupt_or_end(
            app, Command(resume=feedback), config,
        )
    except Exception as e:
        logger.exception("continue_workflow failed")
        return [_text(f"Workflow error: {e}")]

    messages: List[Any] = list(_progress_to_text_content(progress))

    if interrupt_payload is not None:
        messages.append(_text(_format_interrupt_message(interrupt_payload)))
        return messages

    # Workflow finished
    save_ok = False
    try:
        snapshot = app.get_state(config)
        if snapshot and getattr(snapshot, "values", None):
            final_state = dict(snapshot.values)
            if final_state:
                project_name = final_state.get("user_query", "resumed_project")[:40]
                storage = FileStorage()
                storage.save_project(final_state, project_name)
                messages.append(_text(f"✅ Workflow resumed to completion. Project saved."))
                save_ok = True
    except Exception as e:
        messages.append(_text(f"⚠️ Could not save final state: {e}"))

    if not save_ok and not any("⚠️" in (m.text if hasattr(m, "text") else str(m)) for m in messages):
        messages.append(_text("(Note: no persisted state — workflow may have ended early.)"))

    return messages if messages else [_text("Workflow resumed and completed.")]


async def get_project_status_tool(arguments: dict) -> List[Any]:
    project_name = arguments.get("project_name", "")
    storage = FileStorage()
    projects = storage.list_projects()

    if project_name not in projects:
        return [_text(f"Project '{project_name}' not found.")]

    state = storage.load_project(project_name)
    if not state:
        return [_text(f"Failed to load project '{project_name}'")]

    status = (
        f"📊 **Project Status: {project_name}**\n\n"
        f"**Core Intent**: {state.get('core_intent', 'N/A')[:150]}\n"
        f"**Phase**: {state.get('current_phase', 'N/A')}\n\n"
        f"**Documents**:\n"
        f"- PRD: {'✅' if state.get('prd') else '❌'}\n"
        f"- Tech Stack: {'✅' if state.get('tech_stack') else '❌'}\n"
        f"- Frontend: {'✅' if state.get('frontend_code') else '❌'}\n"
        f"- Test Plan: {'✅' if state.get('test_plan') else '❌'}\n\n"
        f"Use `get_document` to retrieve specific documents."
    )
    return [_text(status)]


async def list_projects_tool(arguments: dict) -> List[Any]:
    storage = FileStorage()
    projects = storage.list_projects()
    if not projects:
        return [_text("No projects found. Use `run_vibeforge` to start a new project.")]
    project_list = "📁 **Saved Projects**:\n\n" + "".join(f"- {p}\n" for p in projects)
    return [_text(project_list)]


async def get_document_tool(arguments: dict) -> List[Any]:
    project_name = arguments.get("project_name", "")
    document_type = arguments.get("document_type", "")

    storage = FileStorage()
    state = storage.load_project(project_name)
    if not state:
        return [_text(f"Project '{project_name}' not found.")]

    doc_map = {
        "prd": ("PRD", state.get("prd", "")),
        "tech_stack": ("Tech Stack", state.get("tech_stack", "")),
        "test_plan": ("Test Plan", state.get("test_plan", "")),
        "frontend": ("Frontend Code", state.get("frontend_code", "")),
        "sketch": ("Sketch", state.get("sketch_content", "")),
        "final_package": ("Final Package", state.get("final_package", "")),
    }

    if document_type not in doc_map:
        return [_text(
            f"Unknown document type: {document_type}. "
            f"Valid types: {', '.join(doc_map.keys())}"
        )]

    title, content = doc_map[document_type]
    if not content:
        return [_text(f"Document '{title}' not found in project '{project_name}'.")]
    return [_text(f"# {title}\n\n{content}")]


# --------------------------------------------------------------------- #
# New tools (Task 6): reject_phase / refine_document / abort_workflow /
# list_artifacts. These operate on-disk (FileStorage) AND on a paused
# in-memory run when one is available.
# --------------------------------------------------------------------- #


# Map phase names used by callers to the state field they target.
_PHASE_TO_STATE_FIELD = {
    "pm": "prd",
    "architect": "tech_stack",
    "frontend": "frontend_code",
    "tester": "test_plan",
    "sketchpad": "sketch_content",
    "final": "final_package",
}


async def reject_phase_tool(arguments: dict) -> List[Any]:
    """Record a user rejection of a phase's output and (if possible) restart
    that phase in the active workflow.

    Args:
        project_name: existing saved project to mutate.
        phase:        one of pm / architect / frontend / tester / sketchpad / final.
        reason:       free-text rejection feedback (stored + injected into the retry).
        restart:      if True (default) and a workflow is paused for this thread,
                      inject the reason as human_feedback and resume.

    Behaviour:
      * Always persists the rejection on disk (project.json + iteration_log.json)
        so the decision survives MCP session restarts.
      * If the workflow is paused AND ``restart=True``, calls Command(resume=...)
        with the rejection so the next pass loops back through the agent.
      * Returns the updated project state summary + (if restarted) the new
        progress + any new interrupt payload.
    """
    project_name = arguments.get("project_name", "")
    phase = arguments.get("phase", "")
    reason = arguments.get("reason", "")
    restart = bool(arguments.get("restart", True))

    if phase not in _PHASE_TO_STATE_FIELD:
        return [_text(
            f"Unknown phase '{phase}'. Valid: {', '.join(_PHASE_TO_STATE_FIELD)}"
        )]

    target_field = _PHASE_TO_STATE_FIELD[phase]

    storage = FileStorage()
    state = storage.load_project(project_name)
    if not state:
        return [_text(f"Project '{project_name}' not found.")]

    # Update the rejection_feedback index (same shape used by AgentState).
    rejection_index = dict(state.get("rejection_feedback") or {})
    phase_rejections = list(rejection_index.get(phase) or [])
    phase_rejections.append({
        "reason": reason,
        "at": "user_reject_phase_tool",
    })
    rejection_index[phase] = phase_rejections

    # Append to iteration_log too.
    iter_log = list(state.get("iteration_log") or [])
    from datetime import datetime as _dt
    iter_log.append({
        "timestamp": _dt.now().isoformat(),
        "agent": "user",
        "action": "REJECT",
        "target_doc": target_field,
        "reason": reason or "(no reason provided)",
        "resolution": "pending",
    })

    state["rejection_feedback"] = rejection_index
    state["iteration_log"] = iter_log
    # Don't move current_phase forward; leave it where it is so a resume
    # starts from the right place.

    try:
        storage.save_project(state, project_name)
    except Exception as e:
        return [_text(f"Error saving rejection: {e}")]

    msg = (
        f"🛑 Rejected phase '{phase}' on project '{project_name}'.\n"
        f"   target_doc: {target_field}\n"
        f"   reason: {reason or '(none)'}\n"
    )

    # If a workflow is paused for this project and the caller wants a restart,
    # resume with the rejection as feedback.
    if restart:
        thread_id = f"mcp_{project_name}"
        _, app = _find_thread_entry(thread_id)
        if app is not None:
            config = {"configurable": {"thread_id": thread_id}}
            try:
                interrupt_payload, progress = await _stream_until_interrupt_or_end(
                    app, Command(resume=reason or "reject"), config,
                )
                msgs: List[Any] = [_text(msg)]
                msgs.extend(_progress_to_text_content(progress))
                if interrupt_payload is not None:
                    msgs.append(_text(_format_interrupt_message(interrupt_payload)))
                else:
                    msgs.append(_text("✅ Workflow resumed past the rejected phase."))
                return msgs
            except Exception as e:
                logger.exception("reject_phase resume failed")
                return [_text(msg + f"\n⚠️ Resume attempt failed: {e}")]

    msg += "   (No live workflow to restart; the rejection is persisted and will be\n"
    msg += f"    picked up the next time you run `run_vibeforge` with a refined query.)"
    return [_text(msg)]


async def refine_document_tool(arguments: dict) -> List[Any]:
    """Replace a document on disk with a user-supplied revised version.

    Useful when the user wants to manually edit a PRD/TechStack/etc. and then
    continue the workflow from there.

    Args:
        project_name: target project.
        document_type: prd / tech_stack / frontend / test_plan / sketch / final_package.
        new_content: the new document body (Markdown or JSON manifest).
        note: optional free-text note recorded in the iteration_log.
    """
    project_name = arguments.get("project_name", "")
    document_type = arguments.get("document_type", "")
    new_content = arguments.get("new_content", "")
    note = arguments.get("note", "")

    field_map = {
        "prd": "prd",
        "tech_stack": "tech_stack",
        "frontend": "frontend_code",
        "test_plan": "test_plan",
        "sketch": "sketch_content",
        "final_package": "final_package",
    }
    if document_type not in field_map:
        return [_text(
            f"Unknown document_type '{document_type}'. "
            f"Valid: {', '.join(field_map.keys())}"
        )]

    storage = FileStorage()
    state = storage.load_project(project_name)
    if not state:
        return [_text(f"Project '{project_name}' not found.")]

    field = field_map[document_type]
    state[field] = new_content

    if note:
        from datetime import datetime as _dt
        log = list(state.get("iteration_log") or [])
        log.append({
            "timestamp": _dt.now().isoformat(),
            "agent": "user",
            "action": "REFINE",
            "target_doc": field,
            "reason": note,
            "resolution": "applied",
        })
        state["iteration_log"] = log

    try:
        storage.save_project(state, project_name)
    except Exception as e:
        return [_text(f"Error saving refined document: {e}")]

    size = len(new_content)
    return [_text(
        f"✏️ Refined `{document_type}` on '{project_name}' ({size} chars saved)."
        + (f"\n   note: {note}" if note else "")
    )]


async def abort_workflow_tool(arguments: dict) -> List[Any]:
    """Abort a paused workflow for the given thread_id.

    Records the abort on the persisted project (if any) so the user can
    later resume by re-running with a refined query.
    """
    thread_id = arguments.get("thread_id", "")
    reason = arguments.get("reason", "")

    if not thread_id:
        return [_text("Error: thread_id is required.")]

    config_path, app = _find_thread_entry(thread_id)
    aborted = False

    if app is not None:
        # Best-effort: clear the cache entry; the LangGraph app itself
        # cannot be force-terminated, but removing the cache means future
        # continue_workflow calls will report "no active workflow".
        cfg_cache = _RUN_CACHE.get(config_path or "", {})
        if thread_id in cfg_cache:
            cfg_cache.pop(thread_id, None)
        # Also drop the whole config cache so subsequent runs rebuild fresh.
        if config_path and config_path in _RUN_CACHE:
            _RUN_CACHE.pop(config_path, None)
        aborted = True

    # If thread_id looks like mcp_<name>, find that project on disk and record.
    note = ""
    if thread_id.startswith("mcp_"):
        project_name = thread_id[len("mcp_"):]
        storage = FileStorage()
        state = storage.load_project(project_name)
        if state:
            from datetime import datetime as _dt
            log = list(state.get("iteration_log") or [])
            log.append({
                "timestamp": _dt.now().isoformat(),
                "agent": "user",
                "action": "ABORT",
                "target_doc": "",
                "reason": reason or "user aborted",
                "resolution": "aborted",
            })
            state["iteration_log"] = log
            state["current_phase"] = "aborted"
            state["supervisor_signal"] = "HALT"
            try:
                storage.save_project(state, project_name)
                note = f" Project '{project_name}' marked as aborted on disk."
            except Exception as e:
                note = f" (could not persist abort: {e})"

    return [_text(
        f"🛑 Workflow `{thread_id}` aborted."
        + (f" reason: {reason}" if reason else "")
        + note
        + ("" if aborted else " (no live workflow was running — cache clear not needed).")
    )]


async def list_artifacts_tool(arguments: dict) -> List[Any]:
    """List all artefacts in a project's manifest.json (Task 3 protocol)."""
    project_name = arguments.get("project_name", "")
    storage = FileStorage()
    arts = storage.list_artifacts(project_name)
    if arts is None:
        return [_text(
            f"Project '{project_name}' has no manifest.json "
            "(it may pre-date v2.0 storage)."
        )]
    if not arts:
        return [_text(f"Project '{project_name}' has an empty manifest.")]

    lines = [f"📦 **{project_name}** — {len(arts)} artefacts:\n"]
    for a in arts:
        path = a.get("path", "?")
        kind = a.get("kind", "?")
        size = a.get("bytes", 0)
        sha = a.get("sha256_16", "")
        extra = ""
        if a.get("role"):
            extra = f"  [{a['role']}]"
        lines.append(f"- `{path}` ({kind}, {size} B, sha256:{sha}){extra}")
    return [_text("\n".join(lines))]


# --------------------------------------------------------------------- #
# Tool schema definitions
# --------------------------------------------------------------------- #


TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "run_vibeforge",
        "description": (
            "Start VibeForge multi-agent development workflow. Provide your "
            "project idea and the framework will generate PRD, technical "
            "architecture, frontend code and a test plan."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Project idea or requirement description"},
                "config_path": {"type": "string", "default": "vibeforge.yaml"},
                "project_name": {"type": "string", "default": "new_project"},
                "human_feedback": {"type": "string", "default": ""},
            },
            "required": ["query"],
        },
    },
    {
        "name": "continue_workflow",
        "description": "Resume a paused VibeForge workflow. Pass the thread_id from the pause message and your response to the confirmation prompt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string", "description": "Thread ID returned when the workflow paused"},
                "feedback": {"type": "string", "description": "Your response to the confirmation prompt (default: yes)", "default": "yes"},
            },
            "required": ["thread_id"],
        },
    },
    {
        "name": "get_project_status",
        "description": "Get the status of a saved project",
        "inputSchema": {
            "type": "object",
            "properties": {"project_name": {"type": "string"}},
            "required": ["project_name"],
        },
    },
    {
        "name": "list_projects",
        "description": "List all saved VibeForge projects",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_document",
        "description": "Get a specific document from a project",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_name": {"type": "string"},
                "document_type": {
                    "type": "string",
                    "enum": ["prd", "tech_stack", "test_plan", "sketch", "frontend", "final_package"],
                },
            },
            "required": ["project_name", "document_type"],
        },
    },
    {
        "name": "reject_phase",
        "description": (
            "Reject the output of a phase (pm/architect/frontend/tester/sketchpad/final) "
            "and (optionally) restart the workflow from that phase. Persists the rejection "
            "so it survives MCP session restarts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_name": {"type": "string", "description": "Project to reject against"},
                "phase": {"type": "string", "enum": list(_PHASE_TO_STATE_FIELD.keys())},
                "reason": {"type": "string", "description": "Why this phase's output is rejected"},
                "restart": {"type": "boolean", "default": True,
                            "description": "If true and a workflow is paused, resume with the rejection as feedback"},
            },
            "required": ["project_name", "phase"],
        },
    },
    {
        "name": "refine_document",
        "description": "Replace a document on disk (PRD / TechStack / frontend / test plan / sketch / final package) with user-supplied content.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_name": {"type": "string"},
                "document_type": {"type": "string", "enum": ["prd", "tech_stack", "frontend", "test_plan", "sketch", "final_package"]},
                "new_content": {"type": "string"},
                "note": {"type": "string", "description": "Optional note recorded in iteration_log"},
            },
            "required": ["project_name", "document_type", "new_content"],
        },
    },
    {
        "name": "abort_workflow",
        "description": "Abort a paused workflow by thread_id. Records the abort on the persisted project if one exists.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string"},
                "reason": {"type": "string", "default": ""},
            },
            "required": ["thread_id"],
        },
    },
    {
        "name": "list_artifacts",
        "description": "List all artefacts in a project's manifest.json (paths, kinds, sizes, sha256).",
        "inputSchema": {
            "type": "object",
            "properties": {"project_name": {"type": "string"}},
            "required": ["project_name"],
        },
    },
]


def dispatch_tool_call(name: str, arguments: dict) -> Any:
    """Dispatch an MCP tool call by name. Returns an awaitable."""
    if name == "run_vibeforge":
        return run_vibeforge_tool(arguments)
    if name == "continue_workflow":
        return continue_workflow_tool(arguments)
    if name == "get_project_status":
        return get_project_status_tool(arguments)
    if name == "list_projects":
        return list_projects_tool(arguments)
    if name == "get_document":
        return get_document_tool(arguments)
    if name == "reject_phase":
        return reject_phase_tool(arguments)
    if name == "refine_document":
        return refine_document_tool(arguments)
    if name == "abort_workflow":
        return abort_workflow_tool(arguments)
    if name == "list_artifacts":
        return list_artifacts_tool(arguments)
    # Return a safe list instead of raising — the caller awaits this.
    return [_text(f"Unknown tool: {name}")]