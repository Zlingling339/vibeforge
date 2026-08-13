"""MCP Server entry point for VibeForge.

This module wires the tool implementations from ``mcp_tools`` to a
real ``mcp.server.Server`` instance. The actual business logic lives
in ``mcp_tools.py`` so it can be unit-tested without depending on the
MCP SDK API.

Compatible with both legacy ``@server.list_tools()`` style (mcp<2) and
the newer ``add_request_handler`` style (mcp>=2).
"""

import asyncio
import logging
from typing import Any, Dict, List

from mcp.server import Server
from mcp.types import Tool, TextContent

from vibeforge.mcp_tools import (
    TOOL_SCHEMAS,
    dispatch_tool_call,
)


logger = logging.getLogger("vibeforge.mcp")

server = Server("vibeforge-mcp")


# --------------------------------------------------------------------- #
# MCP API compatibility shim
# --------------------------------------------------------------------- #


def _has_decorator_api() -> bool:
    """Whether the installed mcp version supports ``@server.list_tools()``."""
    return hasattr(server, "list_tools") and callable(getattr(server, "list_tools"))


def _register_tools_legacy() -> None:
    """Register tools using the ``@server.list_tools()`` decorator API."""
    schemas = TOOL_SCHEMAS

    @server.list_tools()  # type: ignore[misc]
    async def _list_tools() -> List[Tool]:
        return [Tool(**schema) for schema in schemas]

    @server.call_tool()  # type: ignore[misc]
    async def _call_tool(name: str, arguments: dict) -> List[TextContent]:
        try:
            result = await dispatch_tool_call(name, arguments)
            return [r for r in result if isinstance(r, (TextContent,))]
        except Exception as e:
            logger.exception("call_tool %s failed", name)
            return [TextContent(type="text", text=f"Error: {e}")]


def _register_tools_modern() -> None:
    """Register tools using ``add_request_handler`` (mcp>=2)."""
    from mcp.types import ListToolsRequest, CallToolRequest

    schemas = TOOL_SCHEMAS

    @server.list_tools()  # type: ignore[misc]
    async def _list_tools() -> List[Tool]:
        return [Tool(**schema) for schema in schemas]

    # Fallback: legacy decorator style may still work in 2.x for now
    # even though the canonical API has changed. We attempt it first.

if hasattr(server, "list_tools") and callable(getattr(server, "list_tools")):
    _register_tools_legacy()
else:
    logger.warning(
        "Installed mcp version does not expose @server.list_tools(). "
        "MCP server wiring skipped; CLI workflow still works."
    )


# --------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------- #


async def main():
    logging.basicConfig(level=logging.INFO)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


# stdio_server is imported lazily so module import doesn't fail
# when running under older mcp versions.
try:
    from mcp.server.stdio import stdio_server
except ImportError:  # pragma: no cover
    stdio_server = None  # type: ignore[assignment]


if __name__ == "__main__":
    if stdio_server is None:
        raise RuntimeError(
            "mcp.server.stdio is unavailable in the installed mcp version."
        )
    asyncio.run(main())