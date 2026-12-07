"""Literal content revision vectors protect persisted document identities."""

from pathlib import Path
from typing import Any

import pytest

import mcp_dispatch_store as api

SAMPLES: list[tuple[Any, str]] = [
    ({}, "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"),
    (
        {"é": "雪", "emoji": "🧭"},
        "0f5f679e949853892b626cd53e17b2a6c8da423f23e8e73d0cd5e7872661ef48",
    ),
    (
        {"nested": [[1, True, None], {"z": [[], {}]}]},
        "02caf524d0eca0edf5e48d4af3368885bdb221a15f5cdb50befa88338848e330",
    ),
    (
        [0.1, 1e-07, 1e16, -0.0],
        "fea6d73c5757091a7096dfd5289ccc1c126923bff5e1a29e2ce029987f20c18a",
    ),
    (b"\x00\xff\n", "712450d3c4a79eea9509e75dc1dacdeff58034df538536cfae2da882bd8a0c50"),
    (b"", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    (
        {"control": 'a\n\x01"\\b'},
        "7f1589c0c85c0f2b469d9394fc132da54c15a83a333d296cb439d9867c7ac915",
    ),
    (
        {"z": {"é": False, "a": True}, "a": 2},
        "572d74eb429a08317945e47ef2600953feb69fe4b7f5402ea71851ebf25d9686",
    ),
]


@pytest.mark.parametrize("value,digest", SAMPLES)
def test_content_revisions_are_stable(value: Any, digest: str, tmp_path: Path) -> None:
    assert api.revision_of(value) == digest
    name = "sample.bin" if isinstance(value, bytes) else "sample.json"
    for store in (
        api.MemoryStore(),
        api.DirectoryStore(tmp_path),
        api.GitStore(tmp_path / "git", create=True),
    ):
        assert store.apply([api.Write(name, value, expect=None)]) == {name: digest}
        assert store.read(name).revision == digest
