"""A reentrant, process-scoped advisory file lock for Git store writers."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import local

_thread = local()


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    # The same thread can enter through a WorkingStore and its keeper.
    if not hasattr(_thread, "held"):
        _thread.held = set()
    held: set[Path] = _thread.held
    if path in held:
        yield
        return
    with path.open("a+b") as lock:
        if sys.platform == "win32":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        held.add(path)
        try:
            yield
        finally:
            held.remove(path)
            # Closing the descriptor releases the OS lock, also on process death.
