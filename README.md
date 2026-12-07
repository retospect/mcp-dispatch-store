`mcp-dispatch-store` is a small versioned filesystem for named documents.
It stores JSON values and byte documents behind one typed Python interface.
Writes compare revisions; a unit checks several changes before making any.
Memory, Git, directory and session stores share an executable contract.
Python 3.12 or later; MIT licensed; standard library only.

Install with `pip install mcp-dispatch-store`. Import the names below from
`mcp_dispatch_store`; the contract runner lives in `mcp_dispatch_store.testing`.

```python
from mcp_dispatch_store import MemoryStore, RevisionConflict

store = MemoryStore(by="writer")
first = store.write_json("project/design.json", {"title": "Example"}, expect=None)
try:
    second = store.write_json("project/design.json", {"title": "Revised"}, expect=first)
except RevisionConflict:
    current = store.read("project/design.json")
```

`DocumentStore` is a runtime-checkable protocol. Its methods have the following
signatures; `Any` means a Python value, and `Iterable` accepts a generator too.
All implementations provide the same methods.

| Signature | Result and guarantee |
| --- | --- |
| `names(prefix: str = "") -> list[str]` | Current names, sorted, filtered by a literal string prefix rather than complete path segments. |
| `revision(name: str) -> str \| None` | Current revision, or `None` for an absent document. |
| `read(name: str, revision: str \| None = None) -> Document` | Content and revision together. A requested revision must be held for this name; otherwise raises `DocumentMissing`. |
| `read_json(name: str) -> Any` | A fresh JSON value; requires a `.json` name. |
| `read_bytes(name: str) -> bytes` | The byte content; requires a name without `.json` at the end. |
| `write_json(name: str, value: Any, *, expect: Any) -> str` | Replace a whole JSON value and return its revision. Tuples become lists. |
| `write_bytes(name: str, data: bytes, *, expect: Any) -> str` | Replace byte content and return its revision. Bytearrays and memoryviews are also accepted and copied to bytes. |
| `delete(name: str, *, expect: Any) -> None` | Remove the current document. An absent document raises `DocumentMissing`, even when the expectation would also fail. |
| `versions(name: str) -> list[Version]` | Held states, newest first; an unknown name has no entries. With history, removals have revision `None`, and equal consecutive revisions have one entry. |
| `restore(name: str, revision: str, *, expect: Any) -> str` | Make a held revision current under the same name. A current revision is a checked no-op; `expect=None` can bring back a removed document when history is held. |
| `apply(changes: Iterable[Write \| Delete \| Restore]) -> dict[str, str \| None]` | Apply an ordered unit and return revisions by name, with `None` for removals. |
| `atomic: bool` | Whether a unit survives process death whole or not at all. |
| `history: bool` | Whether earlier states and removals are kept. |

Every mutation requires the keyword `expect`: a revision string means “replace
this state”, `None` means “must be absent”, and `ANY` means “replace whatever is
there”. A mismatch raises `RevisionConflict` and changes nothing.

`apply` checks every name, content, held restore target and expectation before
making changes. Duplicate names raise `ValueError`, unknown change types and
invalid expectation types raise `TypeError`. A refused unit makes no changes.
The directory rule compares against the state before the unit, including
documents it deletes: replacing `a` with `a/b.json` needs two units.
This validation guarantee is distinct from `atomic`: a non-atomic implementation
can leave earlier writes in place if the process dies or an I/O failure occurs
while applying a valid unit.

| Signature or value | Meaning |
| --- | --- |
| `ANY` | Identity sentinel for an unchecked revision expectation. |
| `Write(name: str, content: Any, *, expect: Any)` | Frozen change value for replacing JSON or bytes, chosen by the name. |
| `Delete(name: str, *, expect: Any)` | Frozen change value for removing a document. |
| `Restore(name: str, revision: str, *, expect: Any)` | Frozen change value for making a held revision current. |
| `Document(name: str, revision: str, json: Any = None, data: bytes \| None = None)` | Frozen read result. The name chooses the content field; JSON null also has `json=None`, so do not infer document kind from that field. |
| `Version(revision: str \| None, at: datetime \| None, by: str \| None)` | Frozen history entry, with UTC time and author when known. A removal has revision `None`. |
| `BadName(*args)` | `ValueError` for an invalid path, wrong document kind, or a file/directory clash. |
| `BadDocument(*args)` | `ValueError` for content that JSON or the requested document kind cannot carry. |
| `DocumentMissing(name)` | `KeyError` for an absent document or unheld revision. |
| `RevisionConflict(name: str, expected: str \| None, found: str \| None)` | `RuntimeError` with `name`, `expected` and `found` attributes describing the failed comparison. |
| `MemoryStore(by: str \| None = None, clock: Callable[[], datetime] \| None = None)` | `atomic=True`, `history=True`. Each changing unit gets one UTC time and the given author; a naive clock is UTC, and a backward clock is clamped to the latest history time of the changed names. |
| `GitStore(root: str \| os.PathLike[str], *, by: str \| None = None, create: bool = False)` | `atomic=True`, `history=True`. Read the current branch at HEAD. Each changing unit advances the branch by one commit and updates the touched working files. Requires the Git executable. |
| `WorkingStore(base: DocumentStore, holder: str, keeper: WorkingCopyKeeper)` | `history=False`, with the keeper's `atomic`. Read through to the base and save session edits under a single legal name segment. |
| `DirectoryStore(root: str \| os.PathLike[str], *, create: bool = False)` | `atomic=False`, `history=False`. Keeps documents as files, replacing each through a flushed temporary file; versions contain only the current file's modification time and no author. |
| `copy_documents(src: DocumentStore, dst: DocumentStore, prefix: str = "", *, expect: Any) -> list[str]` | Read current source documents, copy them through one destination `apply`, and return their names. Only `expect=None` and `ANY` are accepted; other destination names remain. |

A Git store opens a repository at its working-tree root. With `create=True`,
a new repository starts with an empty commit on `main`. Git records `by`
(default `mcp-dispatch-store`) as author and committer. Reads and versions
use committed blobs, and revisions use the content hashes described below.
An uncommitted edit, including JSON whitespace, a missing tracked file or an
untracked file at a touched path, raises `RevisionConflict`. Other edits and
staged entries are left alone. The store builds commits with a temporary index.
Git publishes the entire unit by comparing and swapping the branch ref. If
the process dies during the subsequent working-file updates, HEAD still
contains the whole unit, and the files that were not written yet are left as
they were before that commit. The next unit that touches such a file finds it
in exactly that state, takes it for a write that lagged rather than an edit,
and brings it up to date; any other bytes are refused as an edit. A person
who removes a file that the store's last change to it created cannot be told
from such a lagging write, and the store writes the file again.

| Session operation or value | Result and guarantee |
| --- | --- |
| `WorkingStore.commit() -> dict[str, str \| None]` | Submit one base unit with the revision first opened for each name. Success drops the copy. A revision conflict preserves its edits and operations and marks it conflicted. |
| `WorkingStore.discard() -> None` | Drop the session copy and resume reading directly from the base. |
| `WorkingStore.record(op: Any) -> None` | Append a JSON operation to the persisted list. After a conflict the caller can load this list and replay it in a fresh copy. |
| `WorkingStore.conflicted: bool` | A marked copy remains readable and refuses writes, records and commits until discarded. |
| `WorkingCopy` | A detached snapshot. `opened` maps each touched name to its original base revision. `changes` maps names to a `Document` or to `None` for removal. `operations`, `conflicted` and the UTC `touched_at` complete the state. |
| `TransientKeeper()` | Holds copies in memory for the life of this keeper; they are lost when the process exits. |
| `GitKeeper(store: GitStore)` | One commit per save on `session/<holder>`, containing the changed documents and a hidden state file. Adoption transfers the branch and its history. Git forbids `..` and a trailing `.lock` in refs, so dots in those holder names are encoded as `%2E`. |
| `WorkingCopyKeeper` | Runtime-checkable persistence protocol. Both built-in keepers have `atomic=True`. |

Reads create no session state. Each successful session mutation saves a
detached copy before returning. Opening the same holder continues that copy.
The directory rule also applies at commit time, so replacing a published
file with a directory requires two base units.

| Keeper member | Meaning |
| --- | --- |
| `atomic: bool` | Whether saving a copy survives process death whole. |
| `load(holder) -> WorkingCopy \| None` | Read a detached snapshot, or return `None` for a holder without a copy. |
| `save(holder, copy) -> None` | Persist the complete snapshot. |
| `drop(holder) -> None` | Remove the holder's copy if present. |
| `mark_conflicted(holder) -> None` | Persist the conflict mark and touch time. |
| `orphans(idle_seconds) -> list[str]` | List holders last touched longer ago than the given interval. Git uses commit times, in whole seconds. |
| `adopt(holder, new_holder) -> None` | Transfer the copy to an unused holder. An occupied destination raises `FileExistsError`. |

`DirectoryStore` is deprecated and will be removed in 0.3. Use `GitStore`
for filesystem-backed documents. Directory stores require an existing
directory unless `create=True`. They write
JSON with `readable_json` and hash its value, so whitespace-only edits do not
change revisions. Illegal paths, hidden files, escaping symlinks and broken
symlinks are omitted from listings; directly accessing an escaping symlink raises
`BadName`. A physical directory cannot be replaced by a document, even if empty.
Where `fcntl` is available, writers lock the root directory for comparison and
replacement, waiting at most 30 seconds before `TimeoutError`. Without it,
comparison and replacement proceed without a lock. Other file editors do not
participate in that lock.

Names are nonempty relative POSIX paths. Each slash-separated segment starts
with an ASCII lowercase letter or digit, then contains only lowercase letters,
digits, `.`, `_` or `-`, and must not end with `.`. Empty segments, leading
slashes, uppercase letters, spaces, backslashes, `.` and `..` are refused.
A document's name cannot be a directory of another document's name. A name
ending exactly in `.json` stores any JSON value; all other names store bytes.

A revision is the lowercase hexadecimal SHA-256 of byte content, or of the UTF-8
encoding of `canonical_json(value)`. Canonical JSON uses Python's
`json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
allow_nan=False)` after validation and tuple-to-list conversion. It has no byte
order mark, spaces or trailing newline. Keys sort by Unicode code point; finite
floats use Python's representation, so `1`, `1.0` and `-0.0` remain distinct.
Non-string object keys, non-finite numbers, surrogate code points, sets and other
unsupported values raise `BadDocument`. Normal JSON escaping applies, with
non-ASCII characters written literally. Existing content always retains its
revision.

| Signature | Guarantee |
| --- | --- |
| `canonical_json(value: Any) -> str` | Validate and spell JSON in the exact revision form above. |
| `readable_json(value: Any) -> str` | Deterministic sorted JSON ending in a newline. Lists and objects fit on one line within 100 characters including indentation; longer collections use one member per line with one-space indentation. |
| `revision_of(content: Any) -> str` | Hash bytes, bytearray or memoryview directly; otherwise hash canonical JSON. |
| `check_name(name: str) -> str` | Return the name unchanged, or raise `BadName` for invalid syntax. |
| `is_json_name(name: str) -> bool` | Test the `.json` suffix without validating the path. |

Store implementations can reuse the following public helpers. Prepare a unit,
hold the backend's required locks, check the occupied names and expectations,
resolve held restores, then write only after every check succeeds. Preparation
alone does not provide synchronization or transaction ownership.

| Signature or value | Guarantee |
| --- | --- |
| `REMOVE` | Identity sentinel for a prepared deletion; compare with `is`. |
| `check_json_name(name: str) -> str` | Return a legal `.json` name; otherwise raise `BadName`. |
| `check_bytes_name(name: str) -> str` | Return a legal non-`.json` name; otherwise raise `BadName`. |
| `parent_names(name: str) -> Iterator[str]` | Yield proper parents shallowest first: `a`, `a/b` for `a/b/c.json`. Does not validate the name. |
| `prepare_changes(changes: Iterable[Write \| Delete \| Restore]) -> list[tuple[str, Any, Any]]` | Validate names, content, expectation types, duplicates and intra-unit directory clashes. Return `(name, expect, content)` steps whose content is plain JSON, bytes, an unresolved `Restore`, or `REMOVE`. |
| `check_directory_rules(occupied: Iterable[str], steps: list[tuple[str, Any, Any]]) -> None` | Check prepared writes and restores against occupied names before the unit, including names to be deleted. Raise `BadName` for an ancestor/descendant clash without changing anything. |
| `check_expectation(name: str, expect: Any, content: Any, found: str \| None) -> None` | Check a prepared step against the current revision. An absent deletion raises `DocumentMissing` first; other mismatches raise `RevisionConflict`, and `ANY` accepts any state. |
| `document_from_bytes(name: str, data: bytes) -> Document` | Decode UTF-8 JSON for `.json` names and compute its canonical revision, raising `BadDocument` for invalid JSON. Other names preserve the bytes; name syntax is not validated. |

`mcp_dispatch_store.testing.check_store(make: Callable[[], Any], api: Any) -> None`
runs the shared contract, with a fresh empty store from `make()` for every rule.
Pass the package as `api`, or an object exposing the same types, sentinels and
errors. A failed assertion names its rule; unexpected exceptions propagate.
The runner itself needs only the standard library, so an external implementation
can prove its behavior without installing pytest.

```python
import mcp_dispatch_store as api
from mcp_dispatch_store.testing import check_store

check_store(api.MemoryStore, api)
# For another backend: check_store(make_fresh_empty_store, api)
```

The contract verifies observable rules, including revision vectors, rejection
without partial writes, history, restore and names. Crash durability and
concurrency guarantees also need tests specific to the implementation.
