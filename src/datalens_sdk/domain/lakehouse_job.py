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
        return cls._result(operation, include_detail=False)

    @classmethod
    def _result(
        cls,
        operation: LakehouseOperation,
        *,
        include_detail: bool,
    ) -> Self:
        if operation.error is not None:
            detail = operation.error.message if include_detail else ""
            message = f"Job creation failed. {detail}" if detail else "Job creation failed"
            raise LakehouseJobCreationError(operation, message)
        job_id = (operation.response or {}).get("id")
        if not operation.done or not isinstance(job_id, str) or not job_id.strip():
            raise translate_invalid_response_error(
                operation="createLakehouseJob",
                reason=f"operation {operation.id!r} did not return a Job ID",
                operation_id=operation.id,
            )
        return cls(job_id=job_id, operation_id=operation.id)


class LakehouseJobCreationError(DataLensError):
    """The operation failed or polling stopped. Inspect operation.error for server details."""

    def __init__(
        self,
        operation: LakehouseOperation,
        message: str,
    ) -> None:
        self.operation = operation
        self.operation_id = operation.id
        super().__init__(f"{message} (operation {operation.id!r})")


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
        """Submit a new Job, uploading missing files, and return its operation."""
        return self._submit(timeout, wait=False)

    def _submit(
        self,
        timeout: float,
        *,
        wait: bool,
    ) -> LakehouseOperation:
        if self._operations is None:
            raise DataLensConfigurationError("Lakehouse Job creation is not bound to client operations")
        seconds = _finite_number(timeout, name="timeout", allow_zero=False)
        return self._operations.create_lakehouse_job(self._spec, deadline=time.monotonic() + seconds, wait=wait)

    def build_and_wait(self, *, timeout: float = 600.0) -> LakehouseJobCreated:
        """Submit and wait with a single time budget for file preparation, RPCs and uploads."""
        # Only the Job HTTP client filters the server message against request credentials.
        return LakehouseJobCreated._result(self._submit(timeout, wait=True), include_detail=True)
