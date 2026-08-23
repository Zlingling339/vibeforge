"""Main entry point for VibeForge CLI.

v2.0 entry contract:
  - Always load .env (cwd / project root / ~/.vibeforge/.env) before reading config.
  - Use load_config_cascade by default — local override wins.
  - Print fingerprint to stderr so users can verify keys/URLs were picked up.
  - --config and --output remain backward-compatible flags.
  - .env keys WIN over shell env (override-by-allowlist). This prevents the
    "I edited .env but the shell's old key is still in use" trap that bit
    users whose MCP client (or a previously-exported shell var) cached a
    stale credential.
"""

import os
import sys
from pathlib import Path


# --------------------------------------------------------------------------- #
# .env loading — must run BEFORE config imports touch os.environ
# --------------------------------------------------------------------------- #


def _load_dotenv_early() -> None:
    """Load .env with **allowlist override**.

    For every variable the .env file explicitly sets, ``.env`` wins over
    whatever was already in ``os.environ``. Variables NOT mentioned in
    .env (e.g. ``PATH``, ``HTTP_PROXY``, ``LANG``) are left alone.

    This means a stale ``export OPENAI_API_KEY=old`` in your shell profile
    is overridden the moment ``.env`` declares ``OPENAI_API_KEY=...``.
    """
    try:
        from dotenv import dotenv_values, load_dotenv
    except ImportError:
        return

    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent / ".env",
        Path.home() / ".vibeforge" / ".env",
    ]
    import logging
    log = logging.getLogger("vibeforge.config")
    for p in candidates:
        if p.exists():
            declared = {k: v for k, v in dotenv_values(p).items() if v is not None}
            # First do a non-destructive load so os.environ has the values…
            load_dotenv(p, override=False)
            # …then explicitly override for the allowlisted keys so .env wins.
            for k, v in declared.items():
                os.environ[k] = v
            log.info("[VibeForge] loaded .env from %s (allowlisted %d keys)", p, len(declared))
            return


_load_dotenv_early()


# --------------------------------------------------------------------------- #
# Imports after env load
# --------------------------------------------------------------------------- #


from vibeforge.adapters.cli import cli  # noqa: E402


def main() -> None:
    """VibeForge CLI entry. Subcommands: run, resume, status, list-projects, init-config, fingerprint."""
    cli()


if __name__ == "__main__":
    sys.exit(main())
