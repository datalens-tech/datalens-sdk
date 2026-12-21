from __future__ import annotations

from collections.abc import Iterator
import time

from pydantic import ValidationError

from datalens_sdk._job_deadline import remaining
from datalens_sdk.api._job_files import PreparedFiles, Snapshot, prepare_files, read_config
from datalens_sdk.api.lakehouse_operation import LakehouseOperationService
from datalens_sdk.converter.lakehouse_job import (
    FileUpload,
    create_payload,
    file_declarations,
)
from datalens_sdk.converter.lakehouse_operation import LakehouseOperationConverter, LakehouseOperationDtoModule
from datalens_sdk.domain.lakehouse_job import LakehouseJobCreationError
from datalens_sdk.domain.lakehouse_operation import LakehouseOperation
from datalens_sdk.domain.ports import LakehouseJobOperations
from datalens_sdk.domain.specs.lakehouse_job import JobFileDeclarations, LakehouseJobCreateSpec
from datalens_sdk.errors import (
    DataLensError,
    DataLensJobTimeoutError,
    DataLensOperationTimeoutError,
    DataLensValidationError,
    translate_invalid_response_error,
)
from datalens_sdk.lakehouse_job_http import LakehouseJobHTTPClient


class LakehouseJobAPI:
    def __init__(self, client: LakehouseJobHTTPClient) -> None:
        self._client = client

    def parse(
        self,
        config: str,
        deadline: float,
    ) -> JobFileDeclarations:
        return file_declarations(self._client.parse({"yamlConfig": config}, deadline))

    def create(
        self,
        payload: dict[str, object],
        files: PreparedFiles,
        deadline: float,
    ) -> dict[str, object]:
        result = self._client.create(payload, deadline)
        if isinstance(result, dict):
            return result
        for instruction in result:
            self._upload(instruction, files, deadline)
        result = self._client.create(payload, deadline)
        if isinstance(result, list):
            raise DataLensError("Lakehouse still requires files after upload")
        return result

    def _upload(
        self,
        instruction: FileUpload,
        files: PreparedFiles,
        deadline: float,
    ) -> None:
        snapshot = files.by_hash.get(instruction.sha256.lower())
        if snapshot is None:
            raise translate_invalid_response_error(operation="createLakehouseJob", reason="unknown file SHA-256")
        self._client.upload(
            instruction, name=snapshot.name, size=snapshot.size, content=_chunks(snapshot, deadline), deadline=deadline
        )

    def poll(
        self,
        payload: dict[str, object],
        deadline: float,
    ) -> dict[str, object]:
        return self._client.poll(payload, deadline)


def _chunks(snapshot: Snapshot, deadline: float) -> Iterator[bytes]:
    with snapshot.file.open("rb") as source:
        while chunk := source.read(1 << 20):
            remaining(deadline)
            yield chunk


class LakehouseJobService(LakehouseJobOperations):
    def __init__(
        self,
        *,
        api: LakehouseJobAPI,
        lakehouse_operations: LakehouseOperationService,
        dto_module: LakehouseOperationDtoModule | None = None,
    ) -> None:
        self._api = api
        self._operations = lakehouse_operations
        self._dto_module = dto_module

    def create_lakehouse_job(
        self,
        spec: LakehouseJobCreateSpec,
        *,
        deadline: float,
        wait: bool,
    ) -> LakehouseOperation:
        try:
            operation = self._create(spec, deadline)
        except TimeoutError:
            raise DataLensJobTimeoutError("Lakehouse Job submission timed out") from None
        return self._wait(operation, deadline) if wait else operation

    def _create(
        self,
        spec: LakehouseJobCreateSpec,
        deadline: float,
    ) -> LakehouseOperation:
        remaining(deadline)
        try:
            root_info = spec.config.parent.stat()
        except OSError as exc:
            raise DataLensValidationError("Cannot access the YAML directory") from exc
        config = read_config(spec.config)
        declarations = self._api.parse(config, deadline)
        with prepare_files(spec.config.parent, declarations, deadline, root_info=root_info) as files:
            payload = create_payload(spec, config, files.metadata)
            raw = self._api.create(payload, files, deadline)
        return self._operation(raw)

    def _operation(
        self,
        raw: dict[str, object],
        *,
        expected_id: str | None = None,
    ) -> LakehouseOperation:
        rpc = "getLakehouseOperation" if expected_id else "createLakehouseJob"
        try:
            operation = LakehouseOperationConverter.to_operation(
                raw, operations=self._operations, operation=rpc, dto_module=self._dto_module
            )
        except ValidationError:
            raise translate_invalid_response_error(operation=rpc, reason="invalid operation") from None
        if not operation.id.strip():
            raise translate_invalid_response_error(operation=rpc, reason="missing operation ID")
        if expected_id is not None and operation.id != expected_id:
            raise translate_invalid_response_error(
                operation=rpc, reason="response ID does not match requested operation ID"
            )
        return operation

    def _wait(
        self,
        operation: LakehouseOperation,
        deadline: float,
    ) -> LakehouseOperation:
        timeout = max(0.0, deadline - time.monotonic())
        try:
            while not operation.done:
                time.sleep(min(1.0, remaining(deadline)))
                operation = self._poll(operation.id, deadline)
        except TimeoutError as exc:
            raise DataLensOperationTimeoutError(
                operation_id=operation.id, timeout=timeout, last_operation=operation
            ) from exc
        except DataLensError as exc:
            raise LakehouseJobCreationError(operation, "Cannot check Job creation") from exc
        if operation.error is not None:
            detail = operation.error.message
            message = f"Job creation failed. {detail}" if detail else "Job creation failed"
            raise LakehouseJobCreationError(operation, message)
        return operation

    def _poll(
        self,
        operation_id: str,
        deadline: float,
    ) -> LakehouseOperation:
        try:
            dto = LakehouseOperationConverter.from_domain_get(operation_id, dto_module=self._dto_module)
        except ValidationError:
            raise translate_invalid_response_error(
                operation="getLakehouseOperation", reason="invalid operation ID"
            ) from None
        return self._operation(self._api.poll(dto.to_payload(), deadline), expected_id=operation_id)
