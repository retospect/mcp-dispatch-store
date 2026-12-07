"""The literal public interface requires owner approval to change."""

import mcp_dispatch_store as api
import mcp_dispatch_store.testing as testing

PUBLIC = {
    "ANY",
    "BadDocument",
    "BadName",
    "WorkingCopyKeeper",
    "GitKeeper",
    "GitStore",
    "TransientKeeper",
    "WorkingCopy",
    "WorkingStore",
    "Delete",
    "DirectoryStore",
    "Document",
    "DocumentMissing",
    "DocumentStore",
    "MemoryStore",
    "REMOVE",
    "Restore",
    "RevisionConflict",
    "Version",
    "Write",
    "canonical_json",
    "check_bytes_name",
    "check_directory_rules",
    "check_expectation",
    "check_json_name",
    "check_name",
    "copy_documents",
    "document_from_bytes",
    "is_json_name",
    "parent_names",
    "prepare_changes",
    "readable_json",
    "revision_of",
}


def test_the_flat_namespace_has_exactly_the_approved_names() -> None:
    assert set(api.__all__) == PUBLIC
    assert len(api.__all__) == len(PUBLIC)
    # Importing the public testing submodule also attaches it to its package.
    assert {name for name in vars(api) if not name.startswith("_")} == PUBLIC | {
        "testing"
    }


def test_the_testing_namespace_has_exactly_the_contract_entry_point() -> None:
    assert testing.__all__ == ["check_store"]
    assert {name for name in vars(testing) if not name.startswith("_")} == {
        "check_store"
    }
