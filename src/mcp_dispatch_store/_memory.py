"""An atomic document store with in-memory history."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from threading import RLock
from typing import Any, cast

from ._changes import REMOVE, check_directory_rules, check_expectation, prepare_changes
from ._json import canonical_json, revision_of
from ._names import check_bytes_name, check_json_name, check_name, is_json_name
from ._types import Delete, Document, DocumentMissing, Restore, Version, Write


class MemoryStore:
    """All states of each name, for the lifetime of the store.

    Each changing unit takes one time from ``clock`` (by default, now in
    UTC) and records ``by`` as its author. A naive clock reads as UTC.
    If the clock goes back, the unit uses the latest time of the names
    it changes.
    """

    atomic = True
    history = True

    def __init__(
        self, by: str | None = None, clock: Callable[[], datetime] | None = None
    ) -> None:
        self._by = by
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)
        self._lock = RLock()
        self._docs: dict[str, str] = {}
        self._content: dict[tuple[str, str], bytes] = {}
        self._versions: dict[str, list[Version]] = {}

    def names(self, prefix: str = "") -> list[str]:
        with self._lock:
            return sorted(n for n in self._docs if n.startswith(prefix))

    def revision(self, name: str) -> str | None:
        with self._lock:
            return self._docs.get(check_name(name))

    def versions(self, name: str) -> list[Version]:
        with self._lock:
            return list(reversed(self._versions.get(check_name(name), [])))

    def read(self, name: str, revision: str | None = None) -> Document:
        check_name(name)
        with self._lock:
            if revision is None:
                revision = self._docs.get(name)
            if revision is None or (name, revision) not in self._content:
                raise DocumentMissing(name)
            content = self._content[name, revision]
        if is_json_name(name):
            # a fresh copy: the caller may change what it was given
            return Document(name, revision, json=json.loads(content))
        return Document(name, revision, data=content)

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
        with self._lock:
            check_directory_rules(self._docs, steps)
            made: dict[str, str | None] = {}
            payloads: dict[tuple[str, str], bytes] = {}
            for name, expect, content in steps:
                found = self.revision(name)
                if isinstance(content, Restore):
                    if (name, content.revision) not in self._content:
                        raise DocumentMissing(name)
                    made[name] = content.revision
                elif content is REMOVE:
                    made[name] = None
                else:
                    data = (
                        canonical_json(content).encode("utf-8")
                        if is_json_name(name)
                        else content
                    )
                    digest = revision_of(data)
                    made[name] = digest
                    payloads[name, digest] = data
                check_expectation(name, expect, content, found)

            changed = [name for name in made if made[name] != self._docs.get(name)]
            if changed:
                at = self._clock()
                at = (
                    at.replace(tzinfo=UTC)
                    if at.utcoffset() is None
                    else at.astimezone(UTC)
                )
                # Keep the whole unit together even if the clock stepped back.
                for name in changed:
                    if name in self._versions:
                        previous = self._versions[name][-1].at
                        if previous is not None:
                            at = max(at, previous)
                self._content.update(payloads)
                for name in changed:
                    revision = made[name]
                    if revision is None:
                        del self._docs[name]
                    else:
                        self._docs[name] = revision
                    self._versions.setdefault(name, []).append(
                        Version(revision, at, self._by)
                    )
            return made
