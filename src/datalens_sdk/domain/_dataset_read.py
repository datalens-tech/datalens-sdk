"""Shape checks shared by the on-demand views of saved dataset content."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Protocol

from datalens_sdk.errors import DataLensValidationError

if TYPE_CHECKING:
    from datalens_sdk.domain.dataset_rls import SavedRLSRule
    from datalens_sdk.domain.dataset_structure import DatasetJoin, SourceAvatar


class DatasetSectionReader(Protocol):
    """Read one current section without retaining the dataset snapshot."""

    def rules(self, entries: Mapping[str, object]) -> Mapping[str, tuple[SavedRLSRule, ...]]: ...

    def avatars(self, items: Sequence[Mapping[str, object]]) -> Iterable[SourceAvatar]: ...

    def joins(self, items: Sequence[Mapping[str, object]]) -> Iterable[DatasetJoin]: ...


def objects(value: object, path: str) -> Iterator[Mapping[str, object]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise DataLensValidationError(f"{path} must be a sequence")
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise DataLensValidationError(f"{path}[{index}] must be an object")
        yield item


def string(value: object, path: str) -> str:
    if not isinstance(value, str):
        raise DataLensValidationError(f"{path} must be a string")
    return value


def optional_string(value: object, path: str) -> str | None:
    return None if value is None else string(value, path)
