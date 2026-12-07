"""Atomic document units on a Git working tree's current branch."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import suppress
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Any

from ._changes import REMOVE, check_directory_rules, check_expectation, prepare_changes
from ._json import document_from_bytes, readable_json, revision_of
from ._locks import file_lock
from ._names import _directory_of, _legal, check_name, is_json_name, parent_names
from ._repository import Repository
from ._store import StoreMethods
from ._types import (
    BadName,
    Delete,
    Document,
    DocumentMissing,
    Restore,
    RevisionConflict,
    Version,
    Write,
)

_UNIT = "Apply document unit"
_REGULAR = {b"100644", b"100755"}


def encode_content(name: str, content: Any) -> bytes:
    if is_json_name(name):
        return readable_json(content).encode()
    return bytes(content)


class GitStore(StoreMethods):
    """Documents at HEAD, with one compare-and-swap branch update per changing unit."""

    atomic = True
    history = True

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        by: str | None = None,
        create: bool = False,
    ) -> None:
        self._repo = Repository(Path(root), by, create)
        self.root = self._repo.root

    def names(self, prefix: str = "") -> list[str]:
        entries = self._repo.entries(self._repo.tip("HEAD"))
        return sorted(
            n
            for n, (mode, _) in entries.items()
            if mode in _REGULAR and n.startswith(prefix) and _legal(n)
        )

    def _raw(self, name: str, entries: dict[str, tuple[bytes, str]]) -> bytes | None:
        entry = entries.get(name)
        return self._repo.blob(entry[1]) if entry and entry[0] in _REGULAR else None

    def _log(self, name: str, head: str | None) -> Iterator[tuple[str, Version]]:
        if head is None:
            return
        records = self._repo.git(
            "log",
            "-z",
            "--format=%H%x00%ct%x00%an%x00%B",
            "--no-show-signature",
            "--no-notes",
            "--encoding=UTF-8",
            "--no-renames",
            head,
            "--",
            name,
        ).split(b"\0")
        for oid, stamp, author, message in batched(records[:-1], 4):
            commit = oid.decode("ascii")
            lines = message.decode("utf-8", "replace").splitlines()
            revision = None
            for line in lines[1:] if lines[:1] == [_UNIT] else []:
                fields = line.split()
                if fields == ["delete", name]:
                    break
                if (
                    len(fields) == 3
                    and fields[0] in {"write", "restore"}
                    and fields[1] == name
                ):
                    revision = fields[2]
                    break
            else:
                # A pre-existing repository can also contain ordinary human commits.
                raw = self._raw(name, self._repo.entries(commit, name))
                if raw is not None:
                    revision = document_from_bytes(name, raw).revision
            yield (
                commit,
                Version(
                    revision,
                    datetime.fromtimestamp(int(stamp), UTC),
                    author.decode("utf-8", "replace"),
                ),
            )

    def versions(self, name: str) -> list[Version]:
        # Keep the original timestamp when a human reformats equal JSON.
        result: list[Version] = []
        for _, version in reversed(
            list(self._log(check_name(name), self._repo.tip("HEAD")))
        ):
            previous = result[-1].revision if result else None
            if version.revision != previous:
                result.append(version)
        return result[::-1]

    def _held(self, name: str, revision: str, head: str | None) -> bytes:
        for commit, version in self._log(name, head):
            if version.revision == revision:
                raw = self._raw(name, self._repo.entries(commit, name))
                if (
                    raw is not None
                    and document_from_bytes(name, raw).revision == revision
                ):
                    return raw
        raise DocumentMissing(name)

    def read(self, name: str, revision: str | None = None) -> Document:
        check_name(name)
        head = self._repo.tip("HEAD")
        raw = self._raw(name, self._repo.entries(head, name))
        if raw is not None:
            doc = document_from_bytes(name, raw)
            if revision is None or revision == doc.revision:
                return doc
        if revision is None:
            raise DocumentMissing(name)
        return document_from_bytes(name, self._held(name, revision, head))

    def _check_file(
        self, name: str, raw: bytes | None, revision: str | None, head: str | None
    ) -> bool:
        """Refuse a working file a person changed; True when it only lags
        behind ``head``: a write that died after the branch moved leaves the
        file as it was just before the last commit that touched it, and only
        that state counts, since any later unit touching the file repairs or
        refuses it."""
        for above in parent_names(name):
            path = self.root / above
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                if raw is not None:
                    raise RevisionConflict(name, revision, None)
                raise _directory_of(above, name)
        path = self.root / name
        if path.is_symlink():
            raise RevisionConflict(
                name, revision, revision_of(os.fsencode(os.readlink(path)))
            )
        if path.is_dir():
            if raw is not None:
                raise RevisionConflict(name, revision, None)
            raise BadName(f"{name!r} is a directory in the working tree")
        if path.exists() and not path.is_file():
            raise BadName(f"{name!r} is not a regular file")
        try:
            actual = path.read_bytes()
        except FileNotFoundError:
            actual = None
        if actual == raw:
            return False
        before = self._repo.before_last_change(head, name)
        if before is not None:
            if actual is None:
                if before.strip("0") == "":
                    return True
            elif self._repo.blob_id(actual) == before:
                return True
        raise RevisionConflict(
            name, revision, revision_of(actual) if actual is not None else None
        )

    def _checkout(self, name: str, raw: bytes | None, mode: bytes) -> None:
        path = self.root / name
        if raw is None:
            path.unlink()
            for parent in path.parents:
                if parent == self.root:
                    break
                try:
                    parent.rmdir()
                except OSError:
                    break
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temporary = Path(out.name)
            try:
                out.write(raw)
                out.close()
                if mode == b"100755":
                    temporary.chmod(0o755)
                os.replace(temporary, path)
            finally:
                with suppress(FileNotFoundError):
                    temporary.unlink()

    def apply(
        self, changes: Iterable[Write | Delete | Restore]
    ) -> dict[str, str | None]:
        steps = prepare_changes(changes)
        if not steps:
            return {}
        ref = self._repo.branch()
        head = self._repo.tip(ref)
        entries = self._repo.entries(head)
        check_directory_rules(entries, steps)
        files: dict[str, bytes | None] = {}
        modes: dict[str, bytes] = {}
        before: dict[str, tuple[bytes | None, str | None]] = {}
        made: dict[str, str | None] = {}
        lagging: set[str] = set()
        lines = [_UNIT, ""]
        for name, expect, content in steps:
            raw = self._raw(name, entries)
            found = document_from_bytes(name, raw).revision if raw is not None else None
            if content is REMOVE and found is None:
                # Preserve missing-deletion precedence for names under a document.
                if (self.root / name).is_file() or (self.root / name).is_symlink():
                    self._check_file(name, raw, found, head)
                raise DocumentMissing(name)
            if name in entries and entries[name][0] not in _REGULAR:
                raise BadName(f"{name!r} is not a regular Git file")
            if self._check_file(name, raw, found, head):
                lagging.add(name)
            before[name] = raw, found
            if isinstance(content, Restore):
                data = (
                    raw
                    if raw is not None and found == content.revision
                    else self._held(name, content.revision, head)
                )
                if data is not None and is_json_name(name):
                    data = encode_content(name, document_from_bytes(name, data).json)
                revision = content.revision
                lines.append(f"restore {name} {revision}")
            elif content is REMOVE:
                data, revision = None, None
                lines.append(f"delete {name}")
            else:
                data, revision = encode_content(name, content), revision_of(content)
                lines.append(f"write {name} {revision}")
            check_expectation(name, expect, content, found)
            made[name] = revision
            if revision != found:
                files[name] = data
                modes[name] = entries[name][0] if name in entries else b"100644"
        if files or lagging:
            new = (
                self._repo.commit(head, files, "\n".join(lines) + "\n", modes=modes)
                if files
                else None
            )
            with file_lock(self._repo.git_dir / "dispatch-checkout.lock"):
                branch = self._repo.branch()
                if branch != ref:
                    raise RevisionConflict("HEAD", ref, branch)
                tip = self._repo.tip(ref)
                if tip != head:
                    raise RevisionConflict(ref, head, tip)
                for name, (raw, found) in before.items():
                    self._check_file(name, raw, found, head)
                if new is not None:
                    self._repo.move(ref, new, head)
                for name, data in files.items():
                    self._checkout(name, data, modes[name])
                # A file that lagged and that this unit leaves unchanged is
                # brought up to the committed state too.
                for name in lagging - files.keys():
                    raw = before[name][0]
                    mode = entries[name][0] if name in entries else b"100644"
                    if raw is not None or (self.root / name).exists():
                        self._checkout(name, raw, mode)
        return made
