"""Canonical content, readable JSON and decoding stored documents."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from ._names import is_json_name
from ._types import BadDocument, Document

# A collection fits on one line within this many characters, indentation included.
_LINE = 100


def _text(value: str, where: str) -> str:
    """``value``, refused when UTF-8 cannot carry it: a surrogate code
    point that stands alone."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise BadDocument(
            f"{where}: {value!r} holds a surrogate code point, which UTF-8 cannot carry"
        ) from None
    return value


def _plain(value: Any, where: str) -> Any:
    """``value`` as JSON carries it: tuples become lists, and what JSON would
    change silently (a key that is not a string, a float that is not finite,
    any other type) is refused."""
    if isinstance(value, str):
        return _text(value, where)
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise BadDocument(f"{where}: {value!r} is not a JSON number")
        return value
    if isinstance(value, (list, tuple)):
        return [_plain(v, f"{where}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, dict):
        out = {}
        for key, v in value.items():
            if not isinstance(key, str):
                raise BadDocument(f"{where}: the key {key!r} is not a string")
            out[_text(key, where)] = _plain(v, f"{where}.{key}")
        return out
    raise BadDocument(f"{where}: {type(value).__name__} is not a JSON value")


def canonical_json(value: Any) -> str:
    """The one spelling of a JSON value that revisions are taken of: sorted
    keys, no spaces, non-ASCII characters as themselves."""
    return json.dumps(
        _plain(value, "$"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _one_line(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(", ", ": "),
        ensure_ascii=False,
        allow_nan=False,
    )


def _readable(value: Any, depth: int, out: list[str]) -> None:
    text = _one_line(value)
    if not isinstance(value, (dict, list)) or depth + len(text) <= _LINE:
        out.append(text)
        return
    pad = " " * (depth + 1)
    if isinstance(value, dict):
        out.append("{\n")
        keys = sorted(value)
        for i, key in enumerate(keys):
            out.append(f"{pad}{_one_line(key)}: ")
            _readable(value[key], depth + 1, out)
            out.append(",\n" if i < len(keys) - 1 else "\n")
        out.append(" " * depth + "}")
    else:
        out.append("[\n")
        for i, item in enumerate(value):
            out.append(pad)
            _readable(item, depth + 1, out)
            out.append(",\n" if i < len(value) - 1 else "\n")
        out.append(" " * depth + "]")


def readable_json(value: Any) -> str:
    """A JSON value as text a person can read and a diff can show: sorted
    keys, one member per line, and a list or an object on one line when it
    fits there. Ends with a newline. The same value always gives the same
    text."""
    out: list[str] = []
    _readable(_plain(value, "$"), 0, out)
    out.append("\n")
    return "".join(out)


def revision_of(content: Any) -> str:
    """The revision of a document's content: the SHA-256 of the bytes, or of
    the canonical JSON of the value. Whitespace and key order of a JSON
    document at rest do not change it."""
    if isinstance(content, (bytes, bytearray, memoryview)):
        data = bytes(content)
    else:
        data = canonical_json(content).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _parse(name: str, data: bytes) -> Any:
    try:
        return json.loads(data.decode("utf-8"), parse_constant=_refuse_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise BadDocument(f"{name!r} is not JSON: {exc}") from None


def _refuse_constant(text: str) -> Any:
    raise ValueError(f"{text} is not a JSON number")


def document_from_bytes(name: str, data: bytes) -> Document:
    """Decode stored bytes and compute the document's content revision.

    A .json name is parsed as UTF-8 JSON; invalid JSON raises BadDocument.
    Other names keep the bytes unchanged. The name itself is not validated.
    """
    if is_json_name(name):
        value = _parse(name, data)
        return Document(name, revision_of(value), json=value)
    return Document(name, revision_of(data), data=data)
