"""Directory writer lock behaviour."""

import os
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

import mcp_dispatch_store as api


def test_memory_units_share_author_and_time_even_when_the_clock_goes_back() -> None:
    times = iter(
        [
            datetime(2026, 1, 2, 12, tzinfo=timezone(timedelta(hours=2))),
            datetime(2026, 1, 1),
        ]
    )
    store = api.MemoryStore(by="writer", clock=lambda: next(times))
    store.write_json("a.json", 1, expect=None)
    made = store.apply(
        [
            api.Write("a.json", 2, expect=api.ANY),
            api.Write("b.json", 3, expect=None),
        ]
    )
    at = datetime(2026, 1, 2, 10, tzinfo=UTC)
    assert store.versions("a.json")[0] == api.Version(made["a.json"], at, "writer")
    assert store.versions("b.json")[0] == api.Version(made["b.json"], at, "writer")
    # An equal revision must not ask the exhausted clock for another timestamp.
    store.write_json("a.json", 2, expect=made["a.json"])
    assert len(store.versions("a.json")) == 2


def test_directory_revisions_ignore_json_layout_and_report_bad_content(
    tmp_path: Path,
) -> None:
    store = api.DirectoryStore(tmp_path)
    path = tmp_path / "a.json"
    path.write_text(' { "z": 2, "a": 1 }\n', encoding="utf-8")
    revision = store.revision("a.json")
    path.write_text('{"a":1,"z":2}', encoding="utf-8")
    assert store.revision("a.json") == revision == api.revision_of({"a": 1, "z": 2})
    path.write_bytes(b"not json")
    with pytest.raises(api.BadDocument):
        store.read("a.json")


def test_directory_rejects_escaping_links_and_omits_non_documents(
    tmp_path: Path,
) -> None:
    root = tmp_path / "docs"
    store = api.DirectoryStore(root, create=True)
    outside = tmp_path / "outside"
    outside.write_bytes(b"x")
    (root / "escape").symlink_to(outside)
    (root / "broken").symlink_to(root / "absent")
    (root / ".hidden").write_bytes(b"x")
    (root / "README.md").write_bytes(b"x")
    (root / "empty").mkdir()
    assert store.names() == []
    for call in (store.read, store.revision):
        with pytest.raises(api.BadName, match="symbolic link"):
            call("escape")
    with pytest.raises(api.BadName, match="directory"):
        store.apply(
            [
                api.Write("new.txt", b"new", expect=None),
                api.Write("empty", b"replace", expect=None),
            ]
        )
    assert not (root / "new.txt").exists()


def test_a_directory_writer_gives_up_on_a_lock_another_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fcntl = pytest.importorskip("fcntl")
    from mcp_dispatch_store import _directory

    store = api.DirectoryStore(tmp_path / "docs", create=True)
    monkeypatch.setattr(_directory, "_LOCK_WAIT", 0.1)
    held = os.open(store.root, os.O_RDONLY)
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(TimeoutError, match="another writer"):
            store.write_bytes("a.txt", b"x", expect=None)
    finally:
        os.close(held)
    store.write_bytes("a.txt", b"x", expect=None)
