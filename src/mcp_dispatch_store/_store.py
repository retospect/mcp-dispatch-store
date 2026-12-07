"""Single-document operations shared by stores that implement read and apply."""

from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any, cast

from ._names import check_bytes_name, check_json_name
from ._types import Delete, Document, DocumentMissing, Restore, Write


class StoreMethods(ABC):
    @abstractmethod
    def read(self, name: str, revision: str | None = None) -> Document: ...

    @abstractmethod
    def apply(
        self, changes: Iterable[Write | Delete | Restore]
    ) -> dict[str, str | None]: ...

    def revision(self, name: str) -> str | None:
        try:
            return self.read(name).revision
        except DocumentMissing:
            return None

    def read_json(self, name: str) -> Any:
        return self.read(check_json_name(name)).json

    def read_bytes(self, name: str) -> bytes:
        return cast(bytes, self.read(check_bytes_name(name)).data)

    def write_json(self, name: str, value: Any, *, expect: Any) -> str:
        made = self.apply([Write(check_json_name(name), value, expect=expect)])
        return cast(str, made[name])

    def write_bytes(self, name: str, data: bytes, *, expect: Any) -> str:
        made = self.apply([Write(check_bytes_name(name), data, expect=expect)])
        return cast(str, made[name])

    def restore(self, name: str, revision: str, *, expect: Any) -> str:
        self.apply([Restore(name, revision, expect=expect)])
        return revision

    def delete(self, name: str, *, expect: Any) -> None:
        self.apply([Delete(name, expect=expect)])
