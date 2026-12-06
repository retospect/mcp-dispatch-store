"""Shared helpers let other stores implement the same rules using public names."""

import pytest

import mcp_dispatch_store as api


def test_preparation_normalizes_content_without_changing_caller_values() -> None:
    value = {"a": (1, {"é": [2]})}
    steps = api.prepare_changes(
        [
            api.Write("a.json", value, expect=None),
            api.Write("b.bin", bytearray(b"\x00\xff"), expect=api.ANY),
            api.Delete("gone", expect="previous"),
            api.Restore("old.json", "held", expect=None),
        ]
    )
    assert steps[0] == ("a.json", None, {"a": [1, {"é": [2]}]})
    assert steps[1] == ("b.bin", api.ANY, b"\x00\xff")
    assert steps[2] == ("gone", "previous", api.REMOVE)
    assert steps[3] == ("old.json", None, api.Restore("old.json", "held", expect=None))
    steps[0][2]["a"][1]["é"].append(3)
    assert value == {"a": (1, {"é": [2]})}


def test_directory_rules_accept_occupied_names_without_memory_store_internals() -> None:
    steps = api.prepare_changes(
        [api.Delete("a/b", expect=api.ANY), api.Write("a", b"new", expect=None)]
    )
    with pytest.raises(api.BadName, match="directory"):
        api.check_directory_rules(iter(["a/b"]), steps)
    api.check_directory_rules([], steps)
    api.check_directory_rules(
        ["a"], api.prepare_changes([api.Write("a", b"", expect=api.ANY)])
    )
    with pytest.raises(api.BadName, match="directory"):
        api.check_directory_rules(
            ["a"], api.prepare_changes([api.Restore("a/b", "held", expect=None)])
        )


def test_expectation_check_keeps_missing_deletion_error_precedence() -> None:
    with pytest.raises(api.DocumentMissing):
        api.check_expectation("absent", "old", api.REMOVE, None)
    with pytest.raises(api.RevisionConflict) as raised:
        api.check_expectation("a", "old", b"new", "current")
    assert (raised.value.name, raised.value.expected, raised.value.found) == (
        "a",
        "old",
        "current",
    )
    api.check_expectation("a", api.ANY, b"new", "current")
    api.check_expectation("a", None, b"new", None)


def test_name_helpers_validate_document_kind_and_yield_parent_paths() -> None:
    assert api.check_json_name("a/b.json") == "a/b.json"
    assert api.check_bytes_name("a/b.jsonl") == "a/b.jsonl"
    for call, name in (
        (api.check_json_name, "a.txt"),
        (api.check_bytes_name, "a.json"),
        (api.check_json_name, "A.json"),
        (api.check_bytes_name, "a/../b"),
    ):
        with pytest.raises(api.BadName):
            call(name)
    assert list(api.parent_names("a/b/c.json")) == ["a", "a/b"]
    assert list(api.parent_names("a")) == []


def test_decoding_preserves_bytes_and_hashes_json_values() -> None:
    document = api.document_from_bytes("a.json", b' {"b": 2, "a": 1}\n')
    assert document == api.Document(
        "a.json", api.revision_of({"a": 1, "b": 2}), json={"a": 1, "b": 2}
    )
    assert api.document_from_bytes("a.bin", b"\x00\xff") == api.Document(
        "a.bin", api.revision_of(b"\x00\xff"), data=b"\x00\xff"
    )
    for bad in (b"\xff", b"{", b"NaN", b"Infinity", b'"\\ud800"'):
        with pytest.raises(api.BadDocument):
            api.document_from_bytes("a.json", bad)


def test_a_store_can_validate_a_unit_using_only_the_public_helpers() -> None:
    current = {"a.json": b'{"n":1}', "gone": b"x"}
    steps = api.prepare_changes(
        [
            api.Write("a.json", {"n": 2}, expect=api.revision_of({"n": 1})),
            api.Delete("gone", expect=api.ANY),
        ]
    )
    api.check_directory_rules(current, steps)
    for name, expect, content in steps:
        found = api.document_from_bytes(name, current[name]).revision
        api.check_expectation(name, expect, content, found)
    assert current == {"a.json": b'{"n":1}', "gone": b"x"}


def test_contract_failure_names_the_rule() -> None:
    from mcp_dispatch_store.testing import check_store

    class BrokenStore(api.MemoryStore):
        def names(self, prefix: str = "") -> list[str]:
            return []

    with pytest.raises(AssertionError, match="json_is_read_as_it_was_written"):
        check_store(BrokenStore, api)


def test_copy_refuses_a_revision_expectation_before_reading_any_source() -> None:
    class UnreadableStore(api.MemoryStore):
        def names(self, prefix: str = "") -> list[str]:
            raise AssertionError("the source must not be read")

    with pytest.raises(ValueError, match="expect=None"):
        api.copy_documents(UnreadableStore(), api.MemoryStore(), expect="revision")
