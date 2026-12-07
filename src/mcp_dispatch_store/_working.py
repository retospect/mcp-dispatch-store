"""A write-through session copy over any document store."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime
from typing import Any

from ._changes import REMOVE, check_directory_rules, check_expectation, prepare_changes
from ._git_keeper import GitKeeper
from ._json import _plain, revision_of
from ._keeper import TransientKeeper, WorkingCopy, WorkingCopyKeeper, check_holder
from ._names import check_name, is_json_name
from ._store import StoreMethods
from ._types import (
    Delete,
    Document,
    DocumentMissing,
    DocumentStore,
    Restore,
    RevisionConflict,
    Version,
    Write,
)


class WorkingStore(StoreMethods):
    """Overlay one holder's persisted edits on live reads from base."""

    history = False

    def __init__(
        self, base: DocumentStore, holder: str, keeper: WorkingCopyKeeper
    ) -> None:
        self.base = base
        self.holder = check_holder(holder)
        self.keeper = keeper
        self.atomic = keeper.atomic

    def _transaction(self) -> AbstractContextManager[object]:
        # Serialize compound operations for the built-in keepers, including
        # publishing to the base and dropping the session after success.
        if isinstance(self.keeper, (TransientKeeper, GitKeeper)):
            return self.keeper._lock
        return nullcontext()

    @property
    def conflicted(self) -> bool:
        copy = self.keeper.load(self.holder)
        return copy is not None and copy.conflicted

    def _writable(self) -> WorkingCopy:
        copy = self.keeper.load(self.holder) or WorkingCopy()
        if copy.conflicted:
            raise RevisionConflict(self.holder, None, "conflicted")
        return copy

    def _names(self, copy: WorkingCopy | None, prefix: str = "") -> list[str]:
        names = set(self.base.names(prefix))
        if copy is not None:
            for name, doc in copy.changes.items():
                if name.startswith(prefix):
                    if doc is None:
                        names.discard(name)
                    else:
                        names.add(name)
        return sorted(names)

    def names(self, prefix: str = "") -> list[str]:
        return self._names(self.keeper.load(self.holder), prefix)

    def read(self, name: str, revision: str | None = None) -> Document:
        check_name(name)
        copy = self.keeper.load(self.holder)
        if copy and name in copy.changes:
            doc = copy.changes[name]
            if doc is None:
                raise DocumentMissing(name)
        else:
            doc = self.base.read(name)
        if revision is not None and revision != doc.revision:
            raise DocumentMissing(name)
        return doc

    def versions(self, name: str) -> list[Version]:
        revision = self.revision(name)
        return [] if revision is None else [Version(revision, None, None)]

    def _save(self, copy: WorkingCopy) -> None:
        copy.touched_at = datetime.now(UTC)
        self.keeper.save(self.holder, copy)

    def apply(
        self, changes: Iterable[Write | Delete | Restore]
    ) -> dict[str, str | None]:
        steps = prepare_changes(changes)
        with self._transaction():
            copy = self._writable()
            if not steps:
                return {}
            check_directory_rules(self._names(copy), steps)
            made: dict[str, str | None] = {}
            for name, expect, content in steps:
                if name in copy.changes:
                    current = copy.changes[name]
                else:
                    try:
                        current = self.base.read(name)
                    except DocumentMissing:
                        current = None
                found = current.revision if current is not None else None
                if isinstance(content, Restore):
                    if current is None or content.revision != found:
                        raise DocumentMissing(name)
                    doc = current
                elif content is REMOVE:
                    doc = None
                else:
                    revision = revision_of(content)
                    doc = (
                        Document(name, revision, json=content)
                        if is_json_name(name)
                        else Document(name, revision, data=content)
                    )
                check_expectation(name, expect, content, found)
                copy.opened.setdefault(name, found)
                copy.changes[name] = doc
                made[name] = doc.revision if doc is not None else None
            self._save(copy)
            return made

    def record(self, op: Any) -> None:
        with self._transaction():
            copy = self._writable()
            copy.operations.append(_plain(op, "$"))
            self._save(copy)

    def discard(self) -> None:
        with self._transaction():
            self.keeper.drop(self.holder)

    def commit(self) -> dict[str, str | None]:
        with self._transaction():
            copy = self._writable()
            changes: list[Write | Delete] = []
            try:
                for name, opened in copy.opened.items():
                    doc = copy.changes[name]
                    if doc is None:
                        # Creating then deleting an absent name cancels the write.
                        if opened is None:
                            found = self.base.revision(name)
                            if found is not None:
                                raise RevisionConflict(name, None, found)
                        else:
                            changes.append(Delete(name, expect=opened))
                    else:
                        content = doc.json if is_json_name(name) else doc.data
                        changes.append(Write(name, content, expect=opened))
                try:
                    made = self.base.apply(changes)
                except DocumentMissing as e:
                    # A base deletion takes missing-document precedence over expect.
                    name = e.args[0]
                    if name in copy.changes and copy.changes[name] is None:
                        raise RevisionConflict(name, copy.opened[name], None) from e
                    raise
            except RevisionConflict:
                self.keeper.mark_conflicted(self.holder)
                raise
            self.keeper.drop(self.holder)
            return made
