"""Copy the current content of a store in one destination unit."""

from typing import Any

from ._names import is_json_name
from ._types import ANY, DocumentStore, Write


def copy_documents(
    src: DocumentStore, dst: DocumentStore, prefix: str = "", *, expect: Any
) -> list[str]:
    """Copy the current documents in one apply, leaving other destination names alone."""
    if expect is not None and expect is not ANY:
        raise ValueError("Pass expect=None for a first load or ANY to overwrite")
    names = src.names(prefix)
    documents = [src.read(name) for name in names]
    changes = [
        Write(doc.name, doc.json if is_json_name(doc.name) else doc.data, expect=expect)
        for doc in documents
    ]
    dst.apply(changes)
    return names
