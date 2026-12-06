"""Shared preparation and validation for store implementations."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

from ._json import _plain
from ._names import _directory_of, check_name, is_json_name, parent_names
from ._types import (
    ANY,
    BadDocument,
    Delete,
    DocumentMissing,
    Restore,
    RevisionConflict,
    Write,
)

#: Identity sentinel marking a prepared deletion; compare with ``is``.
REMOVE: Final = object()


def _bytes(name: str, data: Any) -> bytes:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise BadDocument(f"{name!r}: bytes expected, got {type(data).__name__}")
    return bytes(data)


def prepare_changes(
    changes: Iterable[Write | Delete | Restore],
) -> list[tuple[str, Any, Any]]:
    """The changes as (name, expect, content), each checked as far as it
    can be without the store. The content is the plain JSON value, the
    bytes, the Restore to resolve, or :data:`REMOVE`."""
    steps: list[tuple[str, Any, Any]] = []
    named: set[str] = set()
    for change in changes:
        if isinstance(change, Write):
            name = check_name(change.name)
            if is_json_name(name):
                content = _plain(change.content, "$")
            else:
                content = _bytes(name, change.content)
        elif isinstance(change, Restore):
            name, content = check_name(change.name), change
        elif isinstance(change, Delete):
            name, content = check_name(change.name), REMOVE
        else:
            raise TypeError(
                f"a change is a Write, Delete or Restore, got {type(change).__name__}"
            )
        expect = change.expect
        if expect is not ANY and expect is not None and not isinstance(expect, str):
            raise TypeError("expect= is a revision, None (must not exist) or ANY")
        if name in named:
            raise ValueError(f"two changes of one unit name {name!r}")
        named.add(name)
        steps.append((name, expect, content))
    written = {name for name, _, content in steps if content is not REMOVE}
    for name, _, content in steps:
        if content is REMOVE:
            continue
        for above in parent_names(name):
            if above in written:
                raise _directory_of(above, name)
    return steps


def check_expectation(name: str, expect: Any, content: Any, found: str | None) -> None:
    """Check a prepared step against the current revision, changing nothing.

    Deleting an absent document raises DocumentMissing before expectation
    comparison. Other mismatches raise RevisionConflict; ANY accepts any state.
    """
    if content is REMOVE and found is None:
        raise DocumentMissing(name)
    if expect is not ANY and expect != found:
        raise RevisionConflict(name, expect, found)


def check_directory_rules(
    occupied: Iterable[str], steps: list[tuple[str, Any, Any]]
) -> None:
    """Check prepared steps against the names occupied before the unit.

    Raise BadName if a written or restored name lies above or below an
    occupied name, including one the unit deletes. Nothing is changed.
    Pass the output of prepare_changes, which checks clashes within the unit.
    """
    occupied = set(occupied)
    # a name that is a document already makes no new directory
    new = [
        name
        for name, _, content in steps
        if content is not REMOVE and name not in occupied
    ]
    if not new:
        return
    under: dict[str, str] = {}
    for there in sorted(occupied):
        for above in parent_names(there):
            under.setdefault(above, there)
    for name in new:
        if name in under:
            raise _directory_of(name, under[name])
        for above in parent_names(name):
            if above in occupied:
                raise _directory_of(above, name)
