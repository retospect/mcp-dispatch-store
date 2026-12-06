# mcp-dispatch-store

Named JSON and byte documents with revisions, checked units and portable tests.
README.md describes the public interface.

## Layout

- `src/mcp_dispatch_store/__init__.py`: the flat public namespace.
- `_types.py`: protocol, values, expectations and errors.
- `_names.py`: names and parent paths.
- `_json.py`: content normalization, canonical revisions, readable JSON and decoding.
- `_changes.py`: preparation, expectation checks and directory rules.
- `_memory.py`, `_directory.py`: the two store implementations.
- `_copy.py`: current-document copying through one destination unit.
- `testing.py`: standard-library-only portable contract runner.
- `tests/`: contract, unit, surface, revision and import-boundary tests.
- `.github/workflows/`: checks, builds and tag-triggered publishing.

## Checks

```sh
uv sync
uv run --offline ruff check .
uv run --offline ruff format --check .
uv run --offline mypy
uv run --offline pytest -q
uv build --offline
```

Use a locally provisioned Python 3.12+ environment when offline dependencies
are unavailable, with `PYTHONPATH=src`. Keep temporary files and caches in the
workspace; pytest uses `.cache/pytest`.

## Rules

- Standard library only at runtime, with `dependencies = []`. Tests need only pytest;
  ruff and mypy are development checks.
- A new public name needs the owner's word. `tests/test_surface.py` is the gate.
- Revisions never change for existing bytes or JSON values. Keep the literal vectors.
- Every refused unit changes nothing. Keep process-death atomicity separate from validation.
- External stores use public helpers and never depend on private modules or mutable internals.
- No secrets, deployment addresses or private paths in shipped files.
- Do not commit, push or tag unless explicitly asked. Do not initialize a repository unless asked.
