"""Documents as files under a directory, with bounded writer locking."""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
import warnings
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from ._changes import REMOVE, check_expectation, prepare_changes
from ._json import document_from_bytes, readable_json, revision_of
from ._names import (
    _directory_of,
    _legal,
    check_bytes_name,
    check_json_name,
    check_name,
    is_json_name,
    parent_names,
)
from ._types import BadName, Delete, Document, DocumentMissing, Restore, Version, Write

# Seconds a directory writer waits for another one before giving up.
_LOCK_WAIT = 30.0


class DirectoryStore:
    """The documents as files under ``root``, one file per document, the
    name as the path below it.

    A JSON document is written as :func:`readable_json`, so that a diff
    shows what changed; its revision is taken of the value, so editing the
    file by hand without changing the value changes nothing. A write goes to
    a temporary file beside the target and is renamed over it: a reader
    sees the old document or the new one, never half of one. A file whose
    path is not a legal name is not a document and is not listed: one that
    starts with a dot (the temporary files, what a version-control tool
    keeps there), one with a capital (a person's ``README.md``). A name
    that a symbolic link would lead out of the root is refused, and such a
    file is not listed; a link that leads to no file is not listed either.

    A name that is a directory under the root cannot be written, whatever
    the directory holds, and a name under a file cannot either
    (:class:`BadName`, before anything is changed).

    The expectations of a unit are compared and its files replaced under
    an exclusive lock on the root directory, so two writers through this
    class do not both win. Where the platform has no ``fcntl`` the
    comparison still happens, without the lock. An editor or a
    ``git checkout`` takes no lock: a caller that must not lose such a
    change passes the revision it read.

    A unit is not atomic here: its files are replaced one after the other,
    in the order given, and a process that dies in between leaves the
    first of them replaced.
    """

    atomic = False
    history = False

    def __init__(self, root: str | os.PathLike[str], *, create: bool = False) -> None:
        warnings.warn(
            "DirectoryStore will be removed in 0.3. Use GitStore.",
            DeprecationWarning,
            stacklevel=2,
        )
        self.root = Path(root)
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
        if not self.root.exists():
            raise FileNotFoundError(f"no directory {str(self.root)!r}")
        if not self.root.is_dir():
            raise NotADirectoryError(f"{str(self.root)!r} is not a directory")
        self._real = self.root.resolve()

    def __repr__(self) -> str:
        return f"DirectoryStore({str(self.root)!r})"

    def _path(self, name: str) -> Path:
        path = self.root.joinpath(*check_name(name).split("/"))
        if not self._inside(path):
            raise BadName(f"{name!r} leads out of the root through a symbolic link")
        return path

    def _inside(self, path: Path) -> bool:
        return path.resolve().is_relative_to(self._real)

    def names(self, prefix: str = "") -> list[str]:
        found = []
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            below = Path(base).relative_to(self.root).as_posix()
            for file in files:
                name = file if below == "." else f"{below}/{file}"
                if not name.startswith(prefix) or not _legal(name):
                    continue
                path = Path(base, file)
                # a link that leads out of the root, or to no file, is no
                # document: `read` would not give it
                if path.is_symlink() and not (self._inside(path) and path.is_file()):
                    continue
                found.append(name)
        return sorted(found)

    def revision(self, name: str) -> str | None:
        try:
            return self.read(name).revision
        except DocumentMissing:
            return None

    @staticmethod
    def _document(name: str, data: bytes) -> Document:
        return document_from_bytes(name, data)

    def versions(self, name: str) -> list[Version]:
        try:
            with self._path(name).open("rb") as file:
                document = self._document(name, file.read())
                at = datetime.fromtimestamp(os.fstat(file.fileno()).st_mtime, UTC)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return []
        return [Version(document.revision, at, None)]

    def read(self, name: str, revision: str | None = None) -> Document:
        try:
            data = self._path(name).read_bytes()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            raise DocumentMissing(name) from None
        document = self._document(name, data)
        if revision is not None and revision != document.revision:
            raise DocumentMissing(name)
        return document

    def read_json(self, name: str) -> Any:
        return self.read(check_json_name(name)).json

    def read_bytes(self, name: str) -> bytes:
        return cast(bytes, self.read(check_bytes_name(name)).data)

    def write_json(self, name: str, value: Any, *, expect: Any) -> str:
        made = self.apply([Write(check_json_name(name), value, expect=expect)])
        return cast(str, made[name])

    def write_bytes(self, name: str, data: bytes, *, expect: Any) -> str:
        made = self.apply([Write(check_bytes_name(name), data, expect=expect)])
        return cast(str, made[name])

    def restore(self, name: str, revision: str, *, expect: Any) -> str:
        self.apply([Restore(name, revision, expect=expect)])
        return revision

    def delete(self, name: str, *, expect: Any) -> None:
        self.apply([Delete(name, expect=expect)])

    def apply(
        self, changes: Iterable[Write | Delete | Restore]
    ) -> dict[str, str | None]:
        steps = prepare_changes(changes)
        paths = {name: self._path(name) for name, _, _ in steps}
        made: dict[str, str | None] = {}
        with self._locked():
            self._clear(steps, paths)
            writes: dict[str, bytes] = {}
            for name, expect, content in steps:
                found = self.revision(name)
                if isinstance(content, Restore):
                    if found is None or content.revision != found:
                        raise DocumentMissing(name)
                    made[name] = found
                elif content is REMOVE:
                    made[name] = None
                else:
                    made[name] = revision_of(content)
                    writes[name] = (
                        readable_json(content).encode("utf-8")
                        if is_json_name(name)
                        else content
                    )
                check_expectation(name, expect, content, found)
            for name, revision in made.items():
                if revision is None:
                    self._remove(paths[name])
                elif name in writes:
                    self._replace(paths[name], writes[name])
        return made

    def _clear(self, steps: list[tuple[str, Any, Any]], paths: dict[str, Path]) -> None:
        """No written name is a directory there, and none lies under a
        file: the operating system would refuse the write, and inside a
        unit only after the changes before it were made."""
        for name, _, content in steps:
            if content is REMOVE:
                continue
            if paths[name].is_dir():
                raise BadName(
                    f"{name!r} is a directory there: the name of one document "
                    "is not a directory of another's"
                )
            for above in parent_names(name):
                path = self.root.joinpath(*above.split("/"))
                if os.path.lexists(path) and not path.is_dir():
                    raise _directory_of(above, name)

    def _remove(self, path: Path) -> None:
        path.unlink()
        # leave no empty directory behind: a directory is not a document
        for parent in path.relative_to(self.root).parents:
            if str(parent) == ".":
                break
            with contextlib.suppress(OSError):
                (self.root / parent).rmdir()

    @staticmethod
    def _replace(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            dir=path.parent, prefix=".tmp-", suffix="-" + path.name
        )
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        try:
            import fcntl
        except ImportError:  # no fcntl on this platform: compare without a lock
            yield
            return
        lock = os.open(self.root, os.O_RDONLY)
        try:
            # Bound how long a writer waits for another process.
            give_up = time.monotonic() + _LOCK_WAIT
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= give_up:
                        raise TimeoutError(
                            f"{self.root}: another writer has held the directory "
                            f"for {_LOCK_WAIT:g} s; end that writer and retry"
                        ) from None
                    time.sleep(0.02)
            yield
        finally:
            os.close(lock)  # closing it releases the lock
