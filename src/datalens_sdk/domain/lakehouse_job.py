from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
import os
from pathlib import Path
import time

from typing_extensions import Self

from datalens_sdk.domain.entry_location import EntryLocation, collection_id_from_location, resolve_entry_location
from datalens_sdk.domain.lakehouse_operation import LakehouseOperation, LakehouseTimestamp, _finite_number
from datalens_sdk.domain.ports import LakehouseJobOperations
from datalens_sdk.domain.specs.lakehouse_job import LakehouseJobCreateSpec
from datalens_sdk.errors import (
    DataLensConfigurationError,
    DataLensError,
    DataLensValidationError,
    translate_invalid_response_error,
)

DEFAULT_JOB_READ_TIMEOUT = 30.0
MAX_JOB_READ_ID_LENGTH = 50


@dataclass(frozen=True, slots=True)
class LakehouseJobCreated:
    job_id: str
    operation_id: str

    @classmethod
    def from_operation(cls, operation: LakehouseOperation) -> Self:
        """Read a completed creation result without issuing another request."""
        if operation.done and operation.error is not None:
            raise LakehouseJobCreationError(operation)
        job_id = (operation.response or {}).get("id")
        if not operation.done or not isinstance(job_id, str) or not job_id.strip():
            raise translate_invalid_response_error(
                operation="createLakehouseJob",
                reason=f"operation {operation.id!r} did not return a Job ID",
                operation_id=operation.id,
            )
        return cls(job_id=job_id, operation_id=operation.id)


class LakehouseJobCreationError(DataLensError):
    """Job creation failed. Inspect operation.error for server details."""

    def __init__(self, operation: LakehouseOperation) -> None:
        self.operation = operation
        self.operation_id = operation.id
        super().__init__(f"Job creation failed (operation {operation.id!r})")


def _required(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataLensValidationError(f"{field} must be a non-empty string")
    return value


def validate_read_id(value: str, field: str) -> str:
    _required(value, field)
    if len(value) > MAX_JOB_READ_ID_LENGTH:
        raise DataLensValidationError(f"{field} must be at most {MAX_JOB_READ_ID_LENGTH} characters")
    return value


@dataclass(frozen=True, slots=True)
class LakehouseJobFile:
    path: str
    alias: str
    sha256: str
    size_bytes: int
    compression_type: str


@dataclass(frozen=True, slots=True)
class LakehouseJob:
    id: str
    name: str
    description: str
    collection_id: str
    cloud_environment_id: str
    created_by_id: str
    created_at: LakehouseTimestamp
    yaml_config: str = field(repr=False)
    files: tuple[LakehouseJobFile, ...]
    raw: Mapping[str, object] = field(repr=False)
    _operations: LakehouseJobOperations | None = field(default=None, repr=False, compare=False)

    def refresh(self, *, timeout: float = DEFAULT_JOB_READ_TIMEOUT) -> LakehouseJob:
        if self._operations is None:
            raise DataLensConfigurationError("Lakehouse Job is not bound to client operations")
        return self._operations.get_lakehouse_job(self.id, timeout=timeout)


@dataclass(frozen=True, slots=True)
class LakehouseJobListOptions:
    collection_id: str
    page_size: int
    page_token: str | None
    timeout: float

    @classmethod
    def create(
        cls,
        *,
        collection: EntryLocation | str,
        page_size: int,
        page_token: str | None,
        timeout: float,
    ) -> LakehouseJobListOptions:
        location = EntryLocation.collection(collection) if isinstance(collection, str) else collection
        resolved = resolve_entry_location(
            location=location, installation="yacloud", allowed_kinds={"collection"}, context="Lakehouse Job listing"
        )
        collection_id = validate_read_id(collection_id_from_location(resolved) or "", "collection")
        if type(page_size) is not int or not 1 <= page_size <= 100:
            raise DataLensValidationError("page_size must be an integer between 1 and 100")
        if page_token is not None and not isinstance(page_token, str):
            raise DataLensValidationError("page_token must be a string")
        seconds = _finite_number(timeout, name="timeout", allow_zero=False)
        return cls(collection_id, page_size, page_token, seconds)


class LakehouseJobCreate:
    def __init__(
        self,
        *,
        installation: str,
        config: str | Path,
        name: str,
        location: EntryLocation,
        cloud_environment_id: str,
        operations: LakehouseJobOperations | None = None,
    ) -> None:
        resolved = resolve_entry_location(
            location=location, installation=installation, allowed_kinds={"collection"}, context="Lakehouse Job creation"
        )
        if not isinstance(config, (str, Path)) or not str(config).strip():
            raise DataLensValidationError("config must be a non-empty YAML file path")
        if os.path.basename(config) in ("", "."):
            raise DataLensValidationError("config must refer to a YAML file")
        self._spec = LakehouseJobCreateSpec(
            config=Path(config),
            name=_required(name, "name"),
            collection_id=_required(collection_id_from_location(resolved) or "", "collection ID"),
            cloud_environment_id=_required(cloud_environment_id, "cloud_environment_id"),
        )
        self._operations = operations

    def description(self, value: str) -> Self:
        if not isinstance(value, str):
            raise DataLensValidationError("description must be a string")
        self._spec = replace(self._spec, description=value)
        return self

    def build(self, *, timeout: float = 600.0) -> LakehouseOperation:
        """Submit the Job and return its operation. Waiting has a separate timeout."""
        if self._operations is None:
            raise DataLensConfigurationError("Lakehouse Job creation is not bound to client operations")
        seconds = _finite_number(timeout, name="timeout", allow_zero=False)
        return self._operations.create_lakehouse_job(self._spec, deadline=time.monotonic() + seconds)
