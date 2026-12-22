"""Shape checks shared by the on-demand views of saved dataset content."""

from collections.abc import Iterator, Mapping, Sequence

from datalens_sdk.errors import DataLensValidationError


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
