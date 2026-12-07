"""Git's refs, commits and working files as seen by another process."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

import mcp_dispatch_store as api


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        env={
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        },
        check=True,
        capture_output=True,
    ).stdout


def test_creation_requires_opt_in_and_starts_empty_on_main(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        api.GitStore(tmp_path)
    assert list(tmp_path.iterdir()) == []
    store = api.GitStore(tmp_path, create=True)
    assert isinstance(store, api.DocumentStore)
    assert git(tmp_path, "branch", "--show-current") == b"main\n"
    assert git(tmp_path, "rev-list", "--count", "HEAD") == b"1\n"
    assert git(tmp_path, "ls-tree", "HEAD") == b""
    git(tmp_path, "switch", "-c", "another")
    api.GitStore(tmp_path, create=True).write_bytes("a", b"one", expect=None)
    assert git(tmp_path, "ls-tree", "main") == b""
    assert git(tmp_path, "show", "another:a") == b"one"


def test_unit_history_and_restore_match_git_objects(tmp_path: Path) -> None:
    store = api.GitStore(tmp_path, by="A Writer", create=True)
    old = store.write_json("a.json", {"b": 2, "a": 1}, expect=None)
    store.apply(
        [api.Write("a.json", None, expect=old), api.Write("gone", b"", expect=None)]
    )
    parent = git(tmp_path, "rev-parse", "HEAD")
    result = store.apply(
        [
            api.Delete("gone", expect=api.ANY),
            api.Restore("a.json", old, expect=api.ANY),
            api.Write("nested/file", b"\0\xff", expect=None),
        ]
    )
    assert git(tmp_path, "rev-parse", "HEAD^") == parent
    assert git(tmp_path, "show", "-s", "--format=%B", "HEAD").decode().splitlines()[
        :5
    ] == [
        "Apply document unit",
        "",
        "delete gone",
        f"restore a.json {old}",
        f"write nested/file {result['nested/file']}",
    ]
    stamp = int(git(tmp_path, "show", "-s", "--format=%ct", "HEAD"))
    version = api.Version(old, datetime.fromtimestamp(stamp, UTC), "A Writer")
    assert store.versions("a.json")[0] == version
    assert [v.revision for v in store.versions("a.json")] == [
        old,
        api.revision_of(None),
        old,
    ]
    assert [v.revision for v in store.versions("gone")] == [None, api.revision_of(b"")]
    assert (
        (tmp_path / "a.json").read_bytes()
        == git(tmp_path, "show", "HEAD:a.json")
        == api.readable_json({"b": 2, "a": 1}).encode()
    )
    assert (tmp_path / "nested/file").read_bytes() == b"\0\xff"
    assert not (tmp_path / "gone").exists()


@pytest.mark.parametrize("dirty", ["layout", "untracked", "removed", "invalid"])
def test_human_changes_are_checked_by_bytes_and_scoped_to_the_unit(
    tmp_path: Path, dirty: str
) -> None:
    store = api.GitStore(tmp_path, create=True)
    path = tmp_path / "human.json"
    if dirty != "untracked":
        # The file's last commit changes it, so no lagging write can leave
        # the working file as a person leaves it here.
        store.write_json(path.name, 0, expect=None)
        store.write_json(path.name, 1, expect=api.revision_of(0))
    if dirty == "removed":
        path.unlink()
    else:
        path.write_bytes(b" 1 " if dirty == "layout" else b"?")
    before = path.read_bytes() if path.exists() else None
    store.write_bytes("other", b"ok", expect=None)
    tip = git(tmp_path, "rev-parse", "HEAD")
    if dirty == "untracked":
        assert store.names() == ["other"]
        assert store.revision(path.name) is None
    else:
        assert store.read_json(path.name) == 1
        assert store.revision(path.name) == api.revision_of(1)
    with pytest.raises(api.RevisionConflict) as exc:
        store.apply(
            [
                api.Delete("other", expect=api.ANY),
                api.Write(path.name, 1, expect=api.ANY),
            ]
        )
    assert exc.value.name == path.name
    assert git(tmp_path, "rev-parse", "HEAD") == tip
    assert (tmp_path / "other").read_bytes() == b"ok"
    assert (path.read_bytes() if path.exists() else None) == before


def test_lost_ref_race_preserves_winning_commit_and_working_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    winner = api.GitStore(tmp_path, by="winner", create=True)
    loser = api.GitStore(tmp_path, by="loser")
    winner_tip = []
    move = loser._repo.move

    def competing_move(ref: str, new: str, old: str | None) -> None:
        winner.write_bytes("file", b"won", expect=None)
        winner_tip.append(git(tmp_path, "rev-parse", ref))
        move(ref, new, old)

    monkeypatch.setattr(loser._repo, "move", competing_move)
    with pytest.raises(api.RevisionConflict):
        loser.apply(
            [
                api.Write("extra", b"", expect=None),
                api.Write("file", b"lost", expect=None),
            ]
        )
    assert winner_tip == [git(tmp_path, "rev-parse", "HEAD")]
    assert loser.names() == ["file"]
    assert loser.read_bytes("file") == (tmp_path / "file").read_bytes() == b"won"
    assert not (tmp_path / "extra").exists()


def test_user_configuration_templates_hooks_identity_and_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    hooks = tmp_path / "template" / "hooks"
    hooks.mkdir(parents=True)
    hook = hooks / "reference-transaction"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(hooks.parent))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Ambient Author")
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "external-index"))
    # Global configuration is independently supplied through the environment.
    config = tmp_path / "gitconfig"
    config.write_text(
        "[commit]\n gpgSign = true\n[user]\n name = Global Name\n", encoding="utf-8"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    store = api.GitStore(root, create=True, by="Store Writer")
    assert not (root / ".git/hooks/reference-transaction").exists()
    git(root, "config", "core.hooksPath", str(hooks))
    git(root, "config", "commit.gpgsign", "true")
    (root / "staged").write_bytes(b"pending")
    git(root, "add", "staged")
    store.write_bytes("a", b"a", expect=None)
    assert git(
        root, "show", "-s", "--format=%an|%ae|%cn|%ce", "HEAD"
    ).decode().strip() == (
        "Store Writer|by@mcp-dispatch-store.invalid|Store Writer|by@mcp-dispatch-store.invalid"
    )
    assert git(root, "show", ":staged") == b"pending"
    assert store.names() == ["a"]
    assert not (tmp_path / "external-index").exists()


def test_existing_history_and_illegal_paths(tmp_path: Path) -> None:
    git(tmp_path, "init", "-b", "existing")
    (tmp_path / "UPPER").write_bytes(b"keep")
    (tmp_path / "a.json").write_bytes(b" 123 ")
    git(tmp_path, "add", ".")
    git(
        tmp_path,
        "-c",
        "user.name=Human",
        "-c",
        "user.email=human@example.invalid",
        "commit",
        "-m",
        "human edit",
    )
    store = api.GitStore(tmp_path)
    assert store.names() == ["a.json"]
    old = store.read("a.json").revision
    store.delete("a.json", expect=old)
    assert store.read("a.json", old).json == 123
    assert store.versions("a.json")[-1].by == "Human"
    store.restore("a.json", old, expect=None)
    assert (tmp_path / "a.json").read_bytes() == api.readable_json(123).encode()
    assert git(tmp_path, "show", "HEAD:UPPER") == b"keep"


def test_directory_constructor_warns_about_its_replacement(tmp_path: Path) -> None:
    with pytest.warns(DeprecationWarning, match=r"0\.3.*GitStore"):
        api.DirectoryStore(tmp_path)


def test_published_unit_survives_interrupted_working_file_updates(
    tmp_path: Path,
) -> None:
    store = api.GitStore(tmp_path, create=True)
    # Kill the writer between the two file replacements, after update-ref.
    code = """
import os
import sys
from mcp_dispatch_store import GitStore, Write

class Interrupted(GitStore):
    def _checkout(self, name, data, mode):
        if name == "second":
            os._exit(23)
        super()._checkout(name, data, mode)

Interrupted(sys.argv[1]).apply([Write("first", b"one", expect=None), Write("second", b"two", expect=None)])
"""
    writer = subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=False)
    assert writer.returncode == 23
    assert (tmp_path / "first").read_bytes() == b"one"
    assert not (tmp_path / "second").exists()
    assert store.read_bytes("first") == b"one" and store.read_bytes("second") == b"two"
    assert git(tmp_path, "rev-list", "--count", "HEAD") == b"2\n"


_KILLED_WRITE = """
import os
import sys
from mcp_dispatch_store import GitStore

class Killed(GitStore):
    def _checkout(self, name, data, mode):
        os._exit(23)

store = Killed(sys.argv[1])
kind, name = sys.argv[2], sys.argv[3]
if kind == "delete":
    store.delete(name, expect=store.revision(name))
else:
    store.write_bytes(name, sys.argv[4].encode(), expect=store.revision(name))
"""


def _kill_between_ref_and_file(root: Path, *args: str) -> None:
    """A writer that dies after update-ref moved the branch and before it
    wrote the working file."""
    writer = subprocess.run(
        [sys.executable, "-c", _KILLED_WRITE, str(root), *args], check=False
    )
    assert writer.returncode == 23


@pytest.mark.parametrize("kind", ["create", "change", "delete"])
def test_a_write_that_died_after_the_branch_moved_is_brought_up_to_date(
    tmp_path: Path, kind: str
) -> None:
    store = api.GitStore(tmp_path, create=True)
    path = tmp_path / "doc"
    if kind != "create":
        store.write_bytes("doc", b"one", expect=None)
    stale = path.read_bytes() if path.exists() else None
    if kind == "delete":
        _kill_between_ref_and_file(tmp_path, "delete", "doc")
        assert store.revision("doc") is None
    else:
        _kill_between_ref_and_file(tmp_path, "write", "doc", "two")
        assert store.read_bytes("doc") == b"two"
    # The working file lags behind the commit; it is not a person's edit.
    assert (path.read_bytes() if path.exists() else None) == stale
    tip = git(tmp_path, "rev-parse", "HEAD")
    store.write_bytes("doc", b"three", expect=store.revision("doc"))
    assert path.read_bytes() == b"three" == store.read_bytes("doc")
    assert git(tmp_path, "rev-parse", "HEAD^") == tip


def test_a_unit_that_changes_nothing_still_repairs_a_lagging_file(
    tmp_path: Path,
) -> None:
    store = api.GitStore(tmp_path, create=True)
    store.write_bytes("doc", b"one", expect=None)
    _kill_between_ref_and_file(tmp_path, "write", "doc", "two")
    tip = git(tmp_path, "rev-parse", "HEAD")
    revision = store.revision("doc")
    assert store.write_bytes("doc", b"two", expect=revision) == revision
    assert (tmp_path / "doc").read_bytes() == b"two"
    assert git(tmp_path, "rev-parse", "HEAD") == tip


def test_bytes_of_an_older_state_are_a_persons_edit(tmp_path: Path) -> None:
    # Only the state before the file's last commit can be a lagging write.
    store = api.GitStore(tmp_path, create=True)
    store.write_bytes("doc", b"one", expect=None)
    store.write_bytes("doc", b"two", expect=api.revision_of(b"one"))
    store.write_bytes("doc", b"three", expect=api.revision_of(b"two"))
    (tmp_path / "doc").write_bytes(b"one")
    tip = git(tmp_path, "rev-parse", "HEAD")
    with pytest.raises(api.RevisionConflict) as exc:
        store.write_bytes("doc", b"four", expect=api.ANY)
    assert exc.value.name == "doc"
    assert git(tmp_path, "rev-parse", "HEAD") == tip
    assert (tmp_path / "doc").read_bytes() == b"one"
