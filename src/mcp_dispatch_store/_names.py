"""Document names and the file/directory rule."""

from __future__ import annotations

import re
from collections.abc import Iterator

from ._types import BadName

_SEGMENT = re.compile(r"[a-z0-9][a-z0-9._-]*\Z")


def check_name(name: str) -> str:
    """``name`` when it is a legal document name, else :class:`BadName`."""
    if not isinstance(name, str) or not name:
        raise BadName(f"a document name is a non-empty string, got {name!r}")
    for segment in name.split("/"):
        if not _SEGMENT.match(segment) or segment.endswith("."):
            raise BadName(
                f"{name!r}: each segment starts with a lower-case letter or a "
                "digit, holds lower-case letters, digits, '.', '_' and '-', does "
                "not end with a dot, and the path is relative"
            )
    return name


def is_json_name(name: str) -> bool:
    """A name that ends in ``.json`` names a JSON document."""
    return name.endswith(".json")


def check_json_name(name: str) -> str:
    """Return a legal .json name; raise BadName for an invalid or bytes name."""
    check_name(name)
    if not is_json_name(name):
        raise BadName(f"{name!r} is not a JSON document: its name must end in .json")
    return name


def check_bytes_name(name: str) -> str:
    """Return a legal non-.json name; raise BadName for an invalid or JSON name."""
    check_name(name)
    if is_json_name(name):
        raise BadName(f"{name!r} is a JSON document: write a value, not bytes")
    return name


def parent_names(name: str) -> Iterator[str]:
    """Yield proper parent paths, shallowest first, without validating the name.

    For ``a/b/c.json`` this yields ``a`` and ``a/b``.
    """
    at = name.find("/")
    while at != -1:
        yield name[:at]
        at = name.find("/", at + 1)


def _directory_of(above: str, below: str) -> BadName:
    return BadName(
        f"{above!r} would be a directory of {below!r}: the name of one "
        "document is not a directory of another's"
    )


def _legal(name: str) -> bool:
    try:
        check_name(name)
    except BadName:
        return False
    return True
