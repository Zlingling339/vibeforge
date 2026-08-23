"""Resilient LLM invocation (保底机制).

What it does:
  * Bounded retry on transient errors (timeout, 429, 5xx) with exponential
    backoff + jitter.
  * On auth/4xx (non-retriable), stop early and raise.
  * After max retries, raise ``LLMUnavailable`` so the caller can decide
    whether to HALT (escalate to user) or degrade gracefully.

This is intentionally a single function rather than a decorator so it can
be unit-tested directly and wrapped around any base LLM.
"""

from __future__ import annotations

import logging
import os
import random
import time
from typing import Any, Callable

logger = logging.getLogger("vibeforge.resilient")


# Default knobs — can be overridden via env vars.
DEFAULT_MAX_RETRIES = int(os.environ.get("VIBEFORGE_LLM_MAX_RETRIES", "3"))
DEFAULT_INITIAL_BACKOFF = float(os.environ.get("VIBEFORGE_LLM_BACKOFF_S", "1.0"))
DEFAULT_BACKOFF_CAP = float(os.environ.get("VIBEFORGE_LLM_BACKOFF_CAP_S", "8.0"))


class LLMUnavailable(RuntimeError):
    """Raised after retries are exhausted. Caller decides HALT vs degrade."""


# Substrings in error messages that indicate a transient failure.
_TRANSIENT_HINTS = (
    "timeout", "timed out", "connection", "reset", "broken pipe",
    "temporarily unavailable", "service unavailable", "server error",
    "bad gateway", "gateway timeout", "rate limit", "429", "500", "502",
    "503", "504", "internal server error", "try again",
)


def _is_transient(exc: BaseException) -> bool:
    msg = (str(exc) or "").lower()
    return any(h in msg for h in _TRANSIENT_HINTS)


def resilient_invoke(
    func: Callable[..., Any],
    *args: Any,
    max_retries: int = DEFAULT_MAX_RETRIES,
    initial_backoff: float = DEFAULT_INITIAL_BACKOFF,
    backoff_cap: float = DEFAULT_BACKOFF_CAP,
    label: str = "llm",
    **kwargs: Any,
) -> Any:
    """Invoke ``func(*args, **kwargs)`` with retry on transient errors.

    Args:
        func: callable (typically ``self.llm.invoke``).
        max_retries: total attempts (1 means no retry).
        initial_backoff: seconds for the first retry sleep.
        backoff_cap: hard upper bound on sleep duration.
        label: human label for log lines ("pm", "frontend", ...).
        **kwargs: forwarded to func.

    Raises:
        LLMUnavailable: after exhausting retries on transient errors.
        The original exception: if it looks non-retriable (4xx auth, schema,
        etc.), we re-raise immediately.
    """
    attempt = 0
    last_exc: BaseException | None = None
    backoff = initial_backoff

    while attempt < max_retries:
        attempt += 1
        try:
            return func(*args, **kwargs)
        except Exception as e:
            last_exc = e
            transient = _is_transient(e)
            if not transient:
                # Auth / bad request / schema error — don't waste retries.
                logger.warning(
                    "[%s] non-retriable LLM error (attempt %d): %s",
                    label, attempt, e,
                )
                raise
            if attempt >= max_retries:
                break
            # Exponential backoff with full jitter to avoid thundering herd.
            sleep_for = min(backoff_cap, backoff) * (0.5 + random.random())
            logger.warning(
                "[%s] transient LLM error (attempt %d/%d): %s — retrying in %.1fs",
                label, attempt, max_retries, e, sleep_for,
            )
            time.sleep(sleep_for)
            backoff = min(backoff_cap, backoff * 2)

    raise LLMUnavailable(
        f"[{label}] LLM unavailable after {max_retries} attempts: {last_exc}"
    ) from last_exc


def is_llm_unavailable(exc: BaseException) -> bool:
    return isinstance(exc, LLMUnavailable)
