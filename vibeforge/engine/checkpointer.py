"""Checkpoint backends for the VibeForge workflow (Task 8).

By default we use ``SqliteSaver`` so that a workflow can be resumed across
process restarts. ``MemorySaver`` is kept for unit tests where persistence
is undesirable.

Usage::

    saver = make_sqlite_saver()
    app = workflow.compile(checkpointer=saver)
    try:
        app.stream(...)
    finally:
        saver.close()

``make_sqlite_saver`` returns an object that exposes ``.close()``; the
underlying langgraph SqliteSaver does NOT implement the context-manager
protocol (langgraph-checkpoint-sqlite 3.x), so we wrap with a tiny shim
that handles ``__enter__`` / ``__exit__`` AND releases the sqlite
connection on close.

BUG-022 fix: ``BaseCheckpointSaver`` defines ``get_tuple`` / ``put`` /
``put_writes`` / ``list`` / ``delete_thread`` as ``raise
NotImplementedError`` placeholders. Because they exist on the parent,
``getattr(wrapper, 'get_tuple')`` resolves to the parent's stub and
NEVER falls through to ``__getattr__``. We therefore explicitly
delegate the abstract methods by name.
"""

import logging
import sqlite3
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence, Union

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver, Checkpoint, CheckpointMetadata, CheckpointTuple, ChannelVersions


logger = logging.getLogger("vibeforge.checkpointer")


DEFAULT_DB_PATH = Path(".vibeforge") / "checkpoints.sqlite"


class _SqliteSaverWrapper(BaseCheckpointSaver):
    """Context-manager + .close() wrapper around langgraph SqliteSaver.

    langgraph-checkpoint-sqlite 3.x removed the ``__enter__/__exit__`` from
    the saver itself. Without closing the underlying sqlite3.Connection
    on Windows we get ``PermissionError`` when tempdir cleanup runs.

    Subclasses ``BaseCheckpointSaver`` so langgraph's ``isinstance``
    validator accepts it. All abstract methods are explicitly delegated
    to the wrapped saver; ``__getattr__`` only handles non-abstract
    members (NOT the NotImplementedError placeholders above).
    """

    def __init__(self, saver, conn: sqlite3.Connection):
        super().__init__()
        self._saver = saver
        self._conn = conn

    # --- Delegated abstract members (parent stubs raise NotImplementedError) --- #
    def get_tuple(self, config: RunnableConfig) -> Optional[CheckpointTuple]:
        return self._saver.get_tuple(config)

    def list(
        self,
        config: Optional[RunnableConfig],
        *,
        filter: Optional[dict] = None,
        before: Optional[RunnableConfig] = None,
        limit: Optional[int] = None,
    ) -> Iterator[CheckpointTuple]:
        return self._saver.list(config, filter=filter, before=before, limit=limit)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self._saver.put(config, checkpoint, metadata, new_versions)

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple],
        task_id: str,
        task_path: str = "",
    ) -> None:
        return self._saver.put_writes(config, writes, task_id, task_path)

    def delete_thread(self, thread_id: str) -> None:
        return self._saver.delete_thread(thread_id)

    # --- Catch-all for non-abstract members on the wrapped saver --- #
    def __getattr__(self, item):
        return getattr(self._saver, item)

    # --- Context-manager shim for langgraph SqliteSaver 3.x --- #
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # pragma: no cover — defensive
            pass


def make_sqlite_saver(db_path: Optional[Union[str, Path]] = None) -> _SqliteSaverWrapper:
    """Construct a sqlite-backed checkpoint saver wrapped for context-manager use.

    Args:
        db_path: file path. ``None`` -> ``.vibeforge/checkpoints.sqlite``.
                 ``":memory:"`` -> in-memory (test-only).
    """
    from langgraph.checkpoint.sqlite import SqliteSaver

    if db_path == ":memory:":
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        return _SqliteSaverWrapper(SqliteSaver(conn), conn)

    p = Path(db_path).expanduser().resolve() if db_path else DEFAULT_DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), check_same_thread=False)
    logger.info("SqliteSaver using %s", p)
    return _SqliteSaverWrapper(SqliteSaver(conn), conn)


def make_memory_saver():
    """In-memory ``MemorySaver`` (test-only)."""
    from langgraph.checkpoint.memory import MemorySaver
    return MemorySaver()
