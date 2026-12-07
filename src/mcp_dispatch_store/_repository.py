"""Git plumbing used by the document branch and session branches."""

from __future__ import annotations

import os
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from ._locks import file_lock
from ._types import RevisionConflict


class Repository:
    def __init__(self, root: Path, by: str | None, create: bool) -> None:
        self.root = root.resolve()
        self.by = by or "mcp-dispatch-store"
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
        if not (self.root / ".git").exists():
            if not create or (
                (self.root / "HEAD").is_file() and (self.root / "objects").is_dir()
            ):
                raise ValueError(f"{root} is not a Git working tree")
            self.git("init", "--template=", "-b", "main")
        if (
            Path(
                os.fsdecode(self.git("rev-parse", "--show-toplevel").rstrip(b"\n"))
            ).resolve()
            != self.root
        ):
            raise ValueError(f"{root} is not the root of a Git working tree")
        git_dir = self.git("rev-parse", "--path-format=absolute", "--git-common-dir")
        self.git_dir = Path(os.fsdecode(git_dir.rstrip(b"\n")))
        branch = self.branch()
        if create and self.tip(branch) is None:
            with file_lock(self.git_dir / "dispatch-checkout.lock"):
                if not self.git("for-each-ref", "--count=1", "refs/heads/"):
                    main = "refs/heads/main"
                    if branch != main:
                        self.git("symbolic-ref", "HEAD", main)
                    self.publish(main, None, {}, "Initialize document store\n")

    def git(
        self,
        *args: str,
        data: bytes = b"",
        index: str | None = None,
        at: datetime | None = None,
    ) -> bytes:
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            in {"PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR"}
        }
        env.update(
            LC_ALL="C",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ATTR_NOSYSTEM="1",
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_AUTHOR_NAME=self.by,
            GIT_COMMITTER_NAME=self.by,
            GIT_AUTHOR_EMAIL="by@mcp-dispatch-store.invalid",
            GIT_COMMITTER_EMAIL="by@mcp-dispatch-store.invalid",
        )
        if at is not None:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = at.isoformat()
        if index is not None:
            env["GIT_INDEX_FILE"] = index
        return subprocess.run(
            [
                "git",
                "--no-pager",
                "-c",
                f"core.hooksPath={os.devnull}",
                "-c",
                "commit.gpgSign=false",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.sparseCheckout=false",
                "-c",
                "core.splitIndex=false",
                "-c",
                "core.ignoreCase=false",
                "-c",
                "i18n.commitEncoding=UTF-8",
                *args,
            ],
            cwd=self.root,
            env=env,
            input=data,
            capture_output=True,
            check=True,
        ).stdout

    def branch(self) -> str:
        ref = self.git("symbolic-ref", "--quiet", "HEAD").decode().strip()
        if not ref.startswith("refs/heads/"):
            raise ValueError("HEAD must name a local branch")
        return ref

    def tip(self, ref: str) -> str | None:
        try:
            return self.git("rev-parse", "--verify", "--quiet", ref).decode().strip()
        except subprocess.CalledProcessError as e:
            if e.returncode == 1:
                return None
            raise

    def entries(self, commit: str | None, *names: str) -> dict[str, tuple[bytes, str]]:
        if commit is None:
            return {}
        args = [] if names else ["-r"]
        records = self.git("ls-tree", "-z", *args, commit, "--", *names)
        entries = {}
        for record in records.split(b"\0")[:-1]:
            header, path = record.split(b"\t", 1)
            mode, _, oid = header.split()
            entries[os.fsdecode(path)] = (mode, oid.decode("ascii"))
        return entries

    def blob(self, oid: str) -> bytes:
        return self.git("cat-file", "blob", oid)

    def blob_id(self, data: bytes) -> str:
        """The object id ``data`` would have as a blob; nothing is written."""
        return self.git("hash-object", "--stdin", data=data).decode().strip()

    def before_last_change(self, head: str | None, name: str) -> str | None:
        """The object id ``name`` had just before the last commit of ``head``
        that touched it, zeros when that commit created it; None when no
        commit touched it."""
        if head is None:
            return None
        log = self.git(
            "log",
            "-n",
            "1",
            "--no-renames",
            "--no-abbrev",
            "--raw",
            "--format=",
            head,
            "--",
            name,
        )
        for line in log.decode().splitlines():
            if line.startswith(":"):
                return line[1:].split("\t", 1)[0].split()[2]
        return None

    def commit(
        self,
        parent: str | None,
        files: dict[str, bytes | None],
        message: str,
        *,
        snapshot: bool = False,
        at: datetime | None = None,
        modes: dict[str, bytes] | None = None,
    ) -> str:
        blobs = {
            name: self.git("hash-object", "-w", "--stdin", data=raw).decode().strip()
            for name, raw in files.items()
            if raw is not None
        }
        with tempfile.TemporaryDirectory() as tmp:
            index = str(Path(tmp) / "index")
            self.git(
                "read-tree",
                "--empty" if snapshot or parent is None else parent,
                index=index,
            )
            for name in files:
                if name in blobs:
                    mode = (modes or {}).get(name, b"100644").decode("ascii")
                    self.git(
                        "update-index",
                        "--add",
                        "--cacheinfo",
                        mode,
                        blobs[name],
                        name,
                        index=index,
                    )
                else:
                    self.git("update-index", "--force-remove", "--", name, index=index)
            tree = self.git("write-tree", index=index).decode().strip()
        parents = ["-p", parent] if parent else []
        return (
            self.git(
                "commit-tree",
                tree,
                *parents,
                data=message.encode(),
                at=at or datetime.now(UTC),
            )
            .decode()
            .strip()
        )

    def move(self, ref: str, new: str, old: str | None) -> None:
        try:
            self.git("update-ref", ref, new, old or "0" * len(new))
        except subprocess.CalledProcessError:
            found = self.tip(ref)
            if found != old:
                raise RevisionConflict(ref, old, found) from None
            raise

    def publish(
        self,
        ref: str,
        parent: str | None,
        files: dict[str, bytes | None],
        message: str,
        *,
        snapshot: bool = False,
        at: datetime | None = None,
    ) -> None:
        new = self.commit(parent, files, message, snapshot=snapshot, at=at)
        self.move(ref, new, parent)
