## 0.2.0

Add GitStore for atomic document units with Git history and protection for
uncommitted edits; a working file left behind by a write that died after
its commit is brought up to date by the next unit that touches it. Add
WorkingStore for write-through session copies with checked publication,
persisted conflicts and operation replay by the caller.
WorkingCopyKeeper and WorkingCopy define the persistence interface
implemented by TransientKeeper (copies in memory, lost when the process
exits) and GitKeeper.

Deprecate DirectoryStore. Its constructor warns that it will be removed in
0.3. Use GitStore for filesystem-backed documents.

The code was adapted by its author from precis-pcb, precis-se and precis-mcp and relicensed under MIT.

## 0.1.0

Initial release of the typed document-store protocol, immutable change and history
values, canonical JSON revisions, memory and directory stores, document copying,
public implementation helpers and a portable standard-library-only contract test.
