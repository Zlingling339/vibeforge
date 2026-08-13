"""Shared helper for extracting interrupt payloads from LangGraph events.

This module is intentionally dependency-free so it can be imported from
both ``adapters.cli`` and ``mcp_server`` (the latter pulls in the
heavy ``mcp`` package at import time).

BUG-018 fix: LangGraph yields events shaped like::

    {"__interrupt__": (Interrupt(value={...}, id="..."),)}

Previously the code checked for a non-existent ``"interrupt"`` event key
and never resumed, so both the CLI and the MCP server stalled at every
human-confirm node. We now defensively extract the payload from any
event shape LangGraph might produce.
"""

from typing import Any, Dict, Optional


def extract_interrupt_payload(event: Any) -> Optional[Dict[str, Any]]:
    """Return the first interrupt payload dict inside ``event``, or None.

    Args:
        event: An item emitted by ``app.stream`` / ``app.astream``.

    Returns:
        The interrupt payload dict, or ``None`` if this event is not
        an interrupt event.
    """
    if not isinstance(event, dict):
        return None
    if "__interrupt__" not in event:
        return None

    raw = event["__interrupt__"]
    interrupts = raw if isinstance(raw, (tuple, list)) else [raw]

    for item in interrupts:
        # LangGraph >=0.2 wraps the payload in an ``Interrupt`` object
        # whose ``.value`` attribute holds the original dict.
        value = getattr(item, "value", None)
        if isinstance(value, dict):
            return value
        if isinstance(item, dict):
            return item

    return None