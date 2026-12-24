from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path
import time

from typing_extensions import Self

from datalens_sdk.domain.entry_location import EntryLocation, collection_id_from_location, resolve_entry_location
from datalens_sdk.domain.lakehouse_operation import LakehouseOperation, _finite_number
from datalens_sdk.domain.ports import LakehouseJobOperations
from datalens_sdk.domain.specs.lakehouse_job import LakehouseJobCreateSpec
from datalens_sdk.errors import (
    DataLensConfigurationError,
    DataLensError,
    DataLensValidationError,
    translate_invalid_response_error,
)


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
