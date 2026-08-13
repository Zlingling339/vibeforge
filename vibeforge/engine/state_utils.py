"""State validation and coercion helpers.

BUG-016: VibeForge state is a plain TypedDict, so any LLM-driven field
can silently become ``None`` and propagate to downstream agents.
This module centralises the defensive reads and writes so producers
and consumers agree on what they get.
"""

from __future__ import annotations

import logging
from typing import Any, List, Optional

logger = logging.getLogger("vibeforge.state")


# --------------------------------------------------------------------------- #
# Reads: defensive accessors
# --------------------------------------------------------------------------- #


def as_text(value: Any, default: str = "", *, field: str = "<state>") -> str:
    """Coerce ``value`` to ``str``, treating ``None`` as ``default``.

    Logs a warning the first time a ``None`` is encountered for a given
    ``field`` within a process (kept simple to avoid extra dependencies).
    """
    if value is None:
        logger.warning("BUG-016: state[%s] was None; using default %r", field, default)
        return default
    if isinstance(value, str):
        return value
    return str(value)


def as_list(value: Any, *, field: str = "<state>") -> List:
    """Coerce ``value`` to ``list``, treating ``None`` and ``str`` as ``[]``.

    Strings are explicitly rejected (rather than iterated) because most
    caller code treats the field as a list of dicts.
    """
    if value is None:
        return []
    if isinstance(value, str):
        logger.warning(
            "BUG-016: state[%s] expected list, got str; using []", field
        )
        return []
    if isinstance(value, list):
        return value
    # Be tolerant of tuple/set but log it.
    try:
        return list(value)
    except TypeError:
        logger.warning(
            "BUG-016: state[%s] not iterable (%s); using []", field, type(value).__name__
        )
        return []


def as_dict(value: Any, *, field: str = "<state>") -> dict:
    """Coerce ``value`` to ``dict``, treating ``None`` as ``{}``."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    logger.warning(
        "BUG-016: state[%s] expected dict, got %s; using {}",
        field,
        type(value).__name__,
    )
    return {}


def as_int(value: Any, default: int = 0, *, field: str = "<state>") -> int:
    """Coerce ``value`` to ``int``, falling back to ``default`` on failure."""
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        logger.warning(
            "BUG-016: state[%s] expected int, got %r; using %s",
            field, value, default,
        )
        return default
