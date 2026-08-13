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
from pathlib import Path
from typing import Any, Dict, List, Optional

from langgraph.types import Command

from vibeforge.config import load_config
from vibeforge.engine.graph import create_workflow
from vibeforge.engine.state import AgentState
from vibeforge.providers.router import LLMRouter
from vibeforge.storage.file_storage import FileStorage
from vibeforge.adapters._interrupt import extract_interrupt_payload as _extract_interrupt_payload


logger = logging.getLogger("vibeforge.mcp")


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


def _get_or_create_workflow(config_path: str):
    """Build (or reuse) a compiled workflow for the given config.

    BUG-021 fix: also caches a per-config ``LLMRouter`` so repeated tool
    calls don't re-instantiate every LLM. The router is shared by all
    workflow builds within a single MCP session lifetime.
    """
    cache_by_config = _RUN_CACHE.setdefault(config_path, {})
    app = cache_by_config.get("app")
    if app is None:
        cfg = load_config(config_path)
        router = LLMRouter(cfg.providers)
        app = create_workflow(cfg.agents, cfg.providers, llm_router=router)
        cache_by_config["app"] = app
        cache_by_config["router"] = router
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


def _resolve_config_path(config_path: str) -> Optional[str]:
    """Resolve a vibeforge.yaml path; returns None if not found."""
    config_file = Path(config_path)
    if config_file.exists():
        return str(config_file)
    for parent in Path.cwd().parents:
        candidate = parent / config_path
        if candidate.exists():
            return str(candidate)
    return None


async def run_vibeforge_tool(arguments: dict) -> List[Any]:
    """Implementation of the ``run_vibeforge`` MCP tool."""
    query = arguments.get("query", "")
    config_path = arguments.get("config_path", "vibeforge.yaml")
    project_name = arguments.get("project_name", "new_project")
    human_feedback = arguments.get("human_feedback", "")

    resolved = _resolve_config_path(config_path)
    if not resolved:
        return [_text(
            f"Error: Configuration file '{config_path}' not found. "
            "Please create a vibeforge.yaml file."
        )]

    try:
        app = _get_or_create_workflow(resolved)
    except Exception as e:
        return [_text(f"Error creating workflow: {e}")]

    thread_id = f"mcp_{project_name}"
    cache_entry = _RUN_CACHE.setdefault(resolved, {})
    cache_entry[thread_id] = {
        "project_name": project_name,
        "config_path": resolved,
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
    try:
        snapshot = app.get_state(config)
        if snapshot and getattr(snapshot, "values", None):
            final_state = dict(snapshot.values)
            storage = FileStorage()
            storage.save_project(final_state, project_name)
            messages.append(_text(f"✅ Project '{project_name}' saved successfully!"))
    except Exception as e:
        messages.append(_text(f"⚠️ Could not save final state: {e}"))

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
    try:
        snapshot = app.get_state(config)
        if snapshot and getattr(snapshot, "values", None):
            final_state = dict(snapshot.values)
            project_name = final_state.get("user_query", "resumed_project")[:40]
            storage = FileStorage()
            storage.save_project(final_state, project_name)
            messages.append(_text(f"✅ Workflow resumed to completion. Project saved."))
    except Exception as e:
        messages.append(_text(f"⚠️ Could not save final state: {e}"))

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
        "description": "Resume a paused VibeForge workflow with user feedback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string"},
                "feedback": {"type": "string", "default": "yes"},
            },
            "required": ["thread_id", "feedback"],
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
    raise ValueError(f"Unknown tool: {name}")