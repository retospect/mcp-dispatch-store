"""Persist each working copy as an independent Git branch."""

from __future__ import annotations

import json
import os
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from urllib.parse import unquote

from ._git import GitStore, encode_content
from ._json import document_from_bytes, readable_json
from ._keeper import WorkingCopy, check_holder
from ._locks import file_lock
from ._names import _legal, check_name, is_json_name
from ._types import Document

_STATE = ".working-copy.json"
_PREFIX = "refs/heads/session/"


def _ref(holder: str) -> str:
    check_holder(holder)
    # Git forbids consecutive dots and a trailing .lock even in a legal holder.
    if ".." in holder or holder.endswith(".lock"):
        holder = holder.replace(".", "%2E")
    return _PREFIX + holder


class GitKeeper:
    """Session branches share the object database but never the base tree or index."""

    atomic = True

    def __init__(self, store: GitStore) -> None:
        self._repo = store._repo

    @property
    def _lock(self) -> AbstractContextManager[None]:
        return file_lock(self._repo.git_dir / "dispatch-sessions.lock")

    def load(self, holder: str) -> WorkingCopy | None:
        tip = self._repo.tip(_ref(holder))
        if tip is None:
            return None
        entries = self._repo.entries(tip)
        state = json.loads(self._repo.blob(entries.pop(_STATE)[1]))
        changes: dict[str, Document | None] = dict.fromkeys(state["removed"])
        for name, (_, oid) in entries.items():
            changes[check_name(name)] = document_from_bytes(name, self._repo.blob(oid))
        return WorkingCopy(
            dict(state["opened"]),
            changes,
            state["operations"],
            state["conflicted"],
            datetime.fromisoformat(state["touched_at"]),
        )

    def save(self, holder: str, copy: WorkingCopy) -> None:
        ref = _ref(holder)
        files: dict[str, bytes | None] = {}
        removed = []
        for name, doc in copy.changes.items():
            check_name(name)
            if doc is None:
                removed.append(name)
            else:
                files[name] = encode_content(
                    name, doc.json if is_json_name(name) else doc.data
                )
        state = dict(
            opened=list(copy.opened.items()),
            removed=removed,
            operations=copy.operations,
            conflicted=copy.conflicted,
            touched_at=copy.touched_at.isoformat(),
        )
        files[_STATE] = readable_json(state).encode()
        with self._lock:
            self._repo.publish(
                ref,
                self._repo.tip(ref),
                files,
                "Save working copy\n",
                snapshot=True,
                at=copy.touched_at,
            )

    def drop(self, holder: str) -> None:
        ref = _ref(holder)
        with self._lock:
            tip = self._repo.tip(ref)
            if tip is not None:
                self._repo.git("update-ref", "-d", ref, tip)

    def mark_conflicted(self, holder: str) -> None:
        with self._lock:
            copy = self.load(holder)
            if copy is None:
                raise KeyError(holder)
            copy.conflicted = True
            copy.touched_at = datetime.now(UTC)
            self.save(holder, copy)

    def orphans(self, idle_seconds: float) -> list[str]:
        rows = self._repo.git(
            "for-each-ref", "--format=%(refname) %(committerdate:unix)", _PREFIX
        )
        cutoff = datetime.now(UTC).timestamp() - idle_seconds
        holders = []
        for row in os.fsdecode(rows).splitlines():
            ref, stamp = row.rsplit(" ", 1)
            holder = unquote(ref.removeprefix(_PREFIX))
            if (
                int(stamp) < cutoff
                and _legal(holder)
                and "/" not in holder
                and _ref(holder) == ref
            ):
                holders.append(holder)
        return sorted(holders)

    def adopt(self, holder: str, new_holder: str) -> None:
        ref, new = _ref(holder), _ref(new_holder)
        with self._lock:
            tip = self._repo.tip(ref)
            if tip is None:
                raise KeyError(holder)
            if self._repo.tip(new) is not None:
                raise FileExistsError(new_holder)
            self._repo.git(
                "update-ref",
                "--stdin",
                data=f"create {new} {tip}\ndelete {ref} {tip}\n".encode(),
            )
