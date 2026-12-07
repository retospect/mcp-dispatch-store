"""The working-copy value, persistence protocol, and transient keeper."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import RLock
from typing import Any, Protocol, runtime_checkable

from ._names import check_name
from ._types import BadName, Document


def check_holder(holder: str) -> str:
    check_name(holder)
    if "/" in holder:
        raise BadName(f"{holder!r}: a holder is a single name segment")
    return holder


@dataclass
class WorkingCopy:
    """A detached snapshot. A missing Document in changes represents a removal."""

    opened: dict[str, str | None] = field(default_factory=dict)
    changes: dict[str, Document | None] = field(default_factory=dict)
    operations: list[Any] = field(default_factory=list)
    conflicted: bool = False
    touched_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@runtime_checkable
class WorkingCopyKeeper(Protocol):
    """Persist snapshots by holder. Loads return an independent value."""

    atomic: bool

    def load(self, holder: str) -> WorkingCopy | None: ...
    def save(self, holder: str, copy: WorkingCopy) -> None: ...
    def drop(self, holder: str) -> None: ...
    def mark_conflicted(self, holder: str) -> None: ...
    def orphans(self, idle_seconds: float) -> list[str]: ...
    def adopt(self, holder: str, new_holder: str) -> None: ...


class TransientKeeper:
    """Working copies held in memory for the lifetime of this keeper."""

    atomic = True

    def __init__(self) -> None:
        self._copies: dict[str, WorkingCopy] = {}
        self._lock = RLock()

    def load(self, holder: str) -> WorkingCopy | None:
        with self._lock:
            return deepcopy(self._copies.get(check_holder(holder)))

    def save(self, holder: str, copy: WorkingCopy) -> None:
        with self._lock:
            self._copies[check_holder(holder)] = deepcopy(copy)

    def drop(self, holder: str) -> None:
        with self._lock:
            self._copies.pop(check_holder(holder), None)

    def mark_conflicted(self, holder: str) -> None:
        with self._lock:
            copy = self._copies[check_holder(holder)]
            copy.conflicted = True
            copy.touched_at = datetime.now(UTC)

    def orphans(self, idle_seconds: float) -> list[str]:
        now = datetime.now(UTC)
        with self._lock:
            return sorted(
                holder
                for holder, copy in self._copies.items()
                if (now - copy.touched_at).total_seconds() > idle_seconds
            )

    def adopt(self, holder: str, new_holder: str) -> None:
        with self._lock:
            copy = self._copies[check_holder(holder)]
            if check_holder(new_holder) in self._copies:
                raise FileExistsError(new_holder)
            self._copies[new_holder] = copy
            del self._copies[holder]
