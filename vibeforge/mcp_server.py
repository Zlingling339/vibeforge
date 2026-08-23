"""MCP Server entry point for VibeForge.

This module wires the tool implementations from ``mcp_tools`` to a
real ``mcp.server.Server`` instance. The actual business logic lives
in ``mcp_tools.py`` so it can be unit-tested without depending on the
MCP SDK API.

Compatible with MCP >= 1.0 using the high-level ``on_*`` callback API
which automatically declares capabilities and registers handlers.
"""

import asyncio
import logging
import os
import sys
from pathlib import Path

# Load .env BEFORE importing config or anything that touches providers.
# Searches: cwd, project root (parent of vibeforge/), ~/.vibeforge/.env
#
# Allowlist override: variables explicitly declared in .env win over any
# shell env (preventing the "stale export OPENAI_API_KEY=... from the
# shell profile keeps winning" trap). Other env vars (PATH, HTTP_PROXY,
# LANG, ...) are not touched.
def _load_dotenv_early() -> None:
    try:
        from dotenv import dotenv_values, load_dotenv
    except ImportError:
        return

    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent / ".env",
        Path.home() / ".vibeforge" / ".env",
    ]
    for p in candidates:
        if p.exists():
            declared = {k: v for k, v in dotenv_values(p).items() if v is not None}
            load_dotenv(p, override=False)
            for k, v in declared.items():
                os.environ[k] = v
            logging.getLogger("vibeforge.config").info(
                "[VibeForge] loaded .env from %s (allowlisted %d keys)", p, len(declared)
            )
            return


_load_dotenv_early()

from mcp.server import Server
from mcp import types as t

from vibeforge.mcp_tools import (
    TOOL_SCHEMAS,
    dispatch_tool_call,
)
from vibeforge.config import load_config_cascade, print_config_fingerprint


logger = logging.getLogger("vibeforge.mcp")


# --- Tool callbacks -------------------------------------------------------- #
# These signatures match ``Server.__init__``'s ``on_list_tools`` and
# ``on_call_tool``. Returning them via the constructor ensures the
# capabilities dict advertises ``tools={}`` to clients (otherwise the
# client never asks ``tools/list`` and reports "0 tools").

async def _on_list_tools(
    ctx: Any,
    params: t.PaginatedRequestParams | None,
) -> t.ListToolsResult:
    """Return the registry of tools this server exposes."""
    tools = [t.Tool(**schema) for schema in TOOL_SCHEMAS]
    return t.ListToolsResult(tools=tools)


async def _on_call_tool(
    ctx: Any,
    params: t.CallToolRequestParams,
) -> t.CallToolResult:
    """Dispatch a tool call to the matching handler."""
    try:
        result = await dispatch_tool_call(params.name, params.arguments or {})
        # Result is a list of TextContent (and possibly other Content blocks)
        contents = [r for r in result if isinstance(r, t.ContentBlock)]
        if not contents:
            contents = [t.TextContent(type="text", text="(no output)")]
        return t.CallToolResult(content=contents)
    except Exception as e:
        logger.exception("tools/call %s failed", params.name)
        return t.CallToolResult(
            content=[t.TextContent(type="text", text=f"Error: {e}")],
            is_error=True,
        )


# --- Server instance ------------------------------------------------------- #
# Passing the callbacks via the constructor registers them AND declares the
# ``tools`` capability so Cursor's MCP client knows to call tools/list.

server = Server(
    "vibeforge-mcp",
    on_list_tools=_on_list_tools,
    on_call_tool=_on_call_tool,
)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )

    # Emit config fingerprint (helps debug "why is my base_url not used?")
    try:
        cfg = load_config_cascade(require_at_least_one=False)
        print_config_fingerprint(cfg, stream=sys.stderr)
    except Exception as exc:
        logger.warning("Config cascade failed: %s", exc)

    from mcp.server.stdio import stdio_server
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(main())
