"""Session lifecycle and keeper persistence, including resumption after conflicts."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import mcp_dispatch_store as api


@pytest.fixture(params=["memory", "git"])
def keeper(request: pytest.FixtureRequest, tmp_path: Path) -> api.WorkingCopyKeeper:
    if request.param == "git":
        return api.GitKeeper(api.GitStore(tmp_path, create=True))
    return api.TransientKeeper()


def test_session_views_and_one_checked_base_unit(keeper: api.WorkingCopyKeeper) -> None:
    class Observed(api.MemoryStore):
        def apply(
            self, changes: Iterable[api.Write | api.Delete | api.Restore]
        ) -> dict[str, str | None]:
            self.unit = list(changes)
            return super().apply(self.unit)

    base = Observed()
    old = base.write_json("edit.json", {"n": 0}, expect=None)
    gone = base.write_bytes("gone", b"before", expect=None)
    session = api.WorkingStore(base, "owner", keeper)
    assert isinstance(session, api.DocumentStore) and isinstance(
        keeper, api.WorkingCopyKeeper
    )
    assert session.atomic == keeper.atomic and not session.history
    assert session.names() == ["edit.json", "gone"]
    assert session.read_json("edit.json") == {"n": 0} and not session.conflicted
    assert keeper.load("owner") is None
    session.apply(
        [
            api.Write("edit.json", {"n": 1}, expect=old),
            api.Delete("gone", expect=gone),
            api.Write("new", b"new", expect=None),
        ]
    )
    latest = session.write_json("edit.json", None, expect=session.revision("edit.json"))
    base.write_bytes("live", b"fall through", expect=None)
    assert session.names() == ["edit.json", "live", "new"]
    assert session.read_bytes("live") == b"fall through"
    assert base.read_bytes("gone") == b"before" and base.read_json("edit.json") == {
        "n": 0
    }
    assert base.revision("new") is None
    with pytest.raises(api.DocumentMissing):
        session.read("gone")
    resumed = api.WorkingStore(base, "owner", keeper)
    assert resumed.commit() == {
        "edit.json": latest,
        "gone": None,
        "new": api.revision_of(b"new"),
    }
    assert set(base.unit) == {
        api.Write("edit.json", None, expect=old),
        api.Delete("gone", expect=gone),
        api.Write("new", b"new", expect=None),
    }
    assert keeper.load("owner") is None
    assert session.names() == base.names() and base.read_json("edit.json") is None


def test_conflict_mark_and_operations_survive_reopening(
    keeper: api.WorkingCopyKeeper,
) -> None:
    base = api.MemoryStore()
    old = base.write_json("a.json", 1, expect=None)
    session = api.WorkingStore(base, "one", keeper)
    session.apply(
        [api.Write("new", b"x", expect=None), api.Write("a.json", 2, expect=old)]
    )
    op = {"set": [2]}
    session.record(op)
    op["set"].clear()
    moved = base.write_json("a.json", 3, expect=old)
    with pytest.raises(api.RevisionConflict) as exc:
        session.commit()
    assert (exc.value.name, exc.value.expected, exc.value.found) == (
        "a.json",
        old,
        moved,
    )
    assert base.revision("new") is None
    resumed = api.WorkingStore(base, "one", keeper)
    assert resumed.conflicted and resumed.read_json("a.json") == 2
    assert keeper.load("one").operations == [{"set": [2]}]
    before = keeper.load("one")
    for action in (
        lambda: resumed.write_bytes("x", b"", expect=None),
        lambda: resumed.record(None),
        resumed.commit,
    ):
        with pytest.raises(api.RevisionConflict):
            action()
    assert keeper.load("one") == before
    resumed.discard()
    assert not session.conflicted and keeper.load("one") is None
    assert session.read_json("a.json") == 3


def test_orphans_and_atomic_adoption(keeper: api.WorkingCopyKeeper) -> None:
    assert keeper.orphans(60) == []
    old = api.WorkingCopy(
        operations=[None], touched_at=datetime.now(UTC) - timedelta(hours=1)
    )
    keeper.save("first", old)
    keeper.save("busy", api.WorkingCopy())
    assert keeper.orphans(60) == ["first"]
    with pytest.raises(FileExistsError):
        keeper.adopt("first", "busy")
    assert keeper.load("first") == old
    keeper.adopt("first", "a..b.lock")
    assert keeper.orphans(60) == ["a..b.lock"]
    assert keeper.load("first") is None and keeper.load("a..b.lock") == old
    keeper.drop("a..b.lock")
    assert keeper.orphans(60) == []


@pytest.mark.parametrize("name", ["", "../holder", ".holder", "UPPER", "two/parts"])
def test_holder_is_one_legal_segment(name: str) -> None:
    with pytest.raises(api.BadName):
        api.WorkingStore(api.MemoryStore(), name, api.TransientKeeper())


def test_double_deletion_marks_conflict_and_transient_creation_cancels(
    keeper: api.WorkingCopyKeeper,
) -> None:
    base = api.MemoryStore()
    session = api.WorkingStore(base, "one", keeper)
    session.write_bytes("x", b"", expect=None)
    session.delete("x", expect=api.ANY)
    assert session.commit() == {} and base.versions("x") == []
    base.write_bytes("x", b"", expect=None)
    session.delete("x", expect=api.ANY)
    base.delete("x", expect=api.ANY)
    with pytest.raises(api.RevisionConflict):
        session.commit()
    assert session.conflicted and session.names() == []


def test_git_session_tree_and_process_resumption(tmp_path: Path) -> None:
    base = api.GitStore(tmp_path, create=True)
    base.write_bytes("base-only", b"published", expect=None)
    keeper = api.GitKeeper(base)
    work = api.WorkingStore(base, "one", keeper)
    work.write_json("copy/a.json", None, expect=None)
    code = """
import sys
from mcp_dispatch_store import GitKeeper, GitStore, WorkingStore
base = GitStore(sys.argv[1])
work = WorkingStore(base, "one", GitKeeper(base))
assert work.read_json("copy/a.json") is None
work.record(["created"])
work.write_bytes("copy/bin", b"data", expect=None)
"""
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True)
    ref = "refs/heads/session/one"
    assert (
        subprocess.check_output(["git", "rev-list", "--count", ref], cwd=tmp_path)
        == b"3\n"
    )
    names = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", ref], cwd=tmp_path
    ).splitlines()
    assert names == [b".working-copy.json", b"copy/a.json", b"copy/bin"]
    assert keeper.load("one").operations == [["created"]]
    assert base.names() == ["base-only"] and not (tmp_path / "copy").exists()
    assert work.read_bytes("copy/bin") == b"data"
    before = base._repo.tip("HEAD")
    work.commit()
    assert (
        subprocess.check_output(["git", "rev-parse", "HEAD^"], cwd=tmp_path)
        .decode()
        .strip()
        == before
    )
    assert keeper.load("one") is None and base.read_bytes("copy/bin") == b"data"
