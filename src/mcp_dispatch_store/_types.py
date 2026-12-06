"""The document protocol, immutable values, expectations and errors."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import KW_ONLY, dataclass
from datetime import datetime
from typing import Any, Final, Protocol, runtime_checkable


class _Any:
    """``expect=ANY``: replace whatever is there."""

    def __repr__(self) -> str:
        return "ANY"


#: Write without comparing revisions.
ANY: Final = _Any()


class BadName(ValueError):
    """The name is not a relative path of plain segments, or it says the
    wrong kind of document, or writing it would make one document's name
    a directory of another's."""


class BadDocument(ValueError):
    """The content is not what the name says: not a JSON value for a
    ``.json`` name (or one JSON cannot carry exactly), not bytes otherwise."""


class DocumentMissing(KeyError):
    """No document of that name at the requested state."""

    def __str__(self) -> str:
        return f"no document {self.args[0]!r}"


class RevisionConflict(RuntimeError):
    """The document is not at the revision the write expected."""

    def __init__(self, name: str, expected: str | None, found: str | None) -> None:
        self.name, self.expected, self.found = name, expected, found
        was = "absent" if found is None else f"at {found[:12]}"
        want = "absent" if expected is None else f"at {expected[:12]}"
        super().__init__(f"{name!r} is {was}; the write expected it {want}")


@dataclass(frozen=True)
class Document:
    """One document as read: its content and the revision of that state.

    The name says where the content is (:func:`is_json_name`): ``json`` for
    a JSON document, ``data`` for bytes; the other is None. A JSON document
    whose value is null has ``json=None`` too, so ask the name, not the
    field."""

    name: str
    revision: str
    json: Any = None
    data: bytes | None = None


@dataclass(frozen=True)
class Version:
    """One state of a name, with its UTC time and author when known."""

    revision: str | None
    at: datetime | None
    by: str | None


@dataclass(frozen=True)
class Write:
    """A change for :meth:`DocumentStore.apply`: replace the document
    ``name`` whole with ``content``, a JSON value for a ``.json`` name and
    bytes for any other."""

    name: str
    content: Any
    _: KW_ONLY
    expect: Any


@dataclass(frozen=True)
class Delete:
    """A change for :meth:`DocumentStore.apply`: remove the document
    ``name``."""

    name: str
    _: KW_ONLY
    expect: Any


@dataclass(frozen=True)
class Restore:
    """Make a revision held for this name current again."""

    name: str
    revision: str
    _: KW_ONLY
    expect: Any


@runtime_checkable
class DocumentStore(Protocol):
    r"""Named documents with revisions.

    The revision is the lower-case hexadecimal SHA-256 of the bytes of a
    bytes document. For a ``.json`` name, hash the UTF-8 bytes of
    ``json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)``
    with no byte order mark or trailing newline. Object keys follow Python's
    lexicographic order of ``str`` by Unicode code point. Integers are decimal.
    Finite floats use Python's ``repr``, with the shortest significant digits
    that round-trip to the same double and Python's choice of notation, as in
    ``1.0``, ``0.1``, ``1e-07``, ``1e+16`` and ``-0.0``. The values ``1`` and
    ``1.0`` have different revisions. Booleans and null are ``true``, ``false``
    and ``null``. Strings are double quoted. Quotes, backslashes and U+0000
    through U+001F are escaped. Quotes and backslashes take a preceding
    backslash. Backspace, form feed, newline, carriage return and tab use
    ``\b``, ``\f``, ``\n``, ``\r`` and ``\t`` respectively. Other controls below
    U+0020 use ``\u`` followed by four lower-case hex digits. Every other
    character is literal. A string or a key with a surrogate code point is
    refused (:class:`BadDocument`): UTF-8 cannot carry it.
    """

    #: Whether :meth:`apply` survives the death of the process whole or not
    #: at all. False: the changes made up to then stay.
    atomic: bool

    #: Whether earlier states, including removals, are kept.
    history: bool

    def names(self, prefix: str = "") -> list[str]:
        """The names that start with ``prefix``, sorted."""
        ...

    def revision(self, name: str) -> str | None:
        """The document's revision, or None when there is none."""
        ...

    def versions(self, name: str) -> list[Version]:
        """States newest first, including removals when history is kept.
        An unknown name has no states. An invalid name raises :class:`BadName`."""
        ...

    def read(self, name: str, revision: str | None = None) -> Document:
        """The current or specified state, or :class:`DocumentMissing`."""
        ...

    def read_json(self, name: str) -> Any:
        """The value of a JSON document. :class:`DocumentMissing`."""
        ...

    def read_bytes(self, name: str) -> bytes:
        """The content of a bytes document. :class:`DocumentMissing`."""
        ...

    def write_json(self, name: str, value: Any, *, expect: Any) -> str:
        """Replace a JSON document whole; returns the new revision."""
        ...

    def write_bytes(self, name: str, data: bytes, *, expect: Any) -> str:
        """Replace a bytes document whole; returns the new revision."""
        ...

    def delete(self, name: str, *, expect: Any) -> None:
        """Remove a document. :class:`DocumentMissing` when there is none."""
        ...

    def restore(self, name: str, revision: str, *, expect: Any) -> str:
        """Make a held state current, or raise :class:`DocumentMissing`."""
        ...

    def apply(
        self, changes: Iterable[Write | Delete | Restore]
    ) -> dict[str, str | None]:
        """Make the changes as one unit, in the order given. Returns the
        new revision by name, None for a document that was removed.

        Before anything is changed every change is checked: its name
        (:class:`BadName`), its content (:class:`BadDocument`), that no
        two changes name one document (``ValueError``), that a document to
        remove or a revision to restore is there (:class:`DocumentMissing`),
        and that each document is in the state its change expects
        (:class:`RevisionConflict`).

        A written or restored name must not be a directory of another document's name
        and must not lie under one (:class:`BadName`). It is compared with
        the documents that are there before the unit, also with one the
        unit removes, and with the other names the unit writes: to put
        ``a/b.json`` where ``a`` was takes two units."""
        ...
