from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
import time
from urllib.parse import urlsplit

from pydantic import ValidationError

from datalens_sdk.api._job_files import PreparedFiles, Snapshot, prepare_files, read_config, remaining_time
from datalens_sdk.api.lakehouse_operation import LakehouseOperationService
from datalens_sdk.converter.lakehouse_job import (
    FileUpload,
    create_payload,
    file_declarations,
    file_uploads,
    upload_detail,
)
from datalens_sdk.converter.lakehouse_operation import LakehouseOperationConverter, LakehouseOperationReadDtoModule
from datalens_sdk.domain.lakehouse_job import LakehouseJobCreationError
from datalens_sdk.domain.lakehouse_operation import LakehouseOperation
from datalens_sdk.domain.ports import LakehouseJobOperations, LakehouseOperationOperations
from datalens_sdk.domain.specs.lakehouse_job import LakehouseJobCreateSpec
from datalens_sdk.errors import (
    DataLensConfigurationError,
    DataLensError,
    DataLensOperationTimeoutError,
    DataLensTransportError,
    RateLimitError,
    ServerError,
    translate_invalid_response_error,
)
from datalens_sdk.http import DEFAULT_RETRY_POLICY, HTTPClientProtocol, PresignedUploadClient, RetryPolicy

_RETRYABLE = frozenset({429, *range(500, 600)})


def _retry_policy(deadline: float) -> RetryPolicy:
    remaining = remaining_time(deadline)
    return RetryPolicy(
        total_timeout=remaining,
        max_attempts=int(remaining) + 1,
        backoff_factor=1.0,
        max_backoff=10.0,
        retryable_status_codes=_RETRYABLE,
    )


class LakehouseJobAPI:
    def __init__(self, client: HTTPClientProtocol) -> None:
        self._client = client

    def parse(
        self,
        config: str,
        deadline: float,
    ) -> dict[str, list[str]]:
        raw = self._client.post_json(
            "/rpc/parseLakehouseJobConfig",
            {"yamlConfig": config},
            retry_policy=replace(DEFAULT_RETRY_POLICY, total_timeout=remaining_time(deadline)),
        )
        return file_declarations(raw)

    def create(
        self,
        payload: dict[str, object],
        deadline: float,
    ) -> dict[str, object] | list[FileUpload]:
        detail: Mapping[str, object] | None = None

        def accept_uploads(status: int, body: object) -> bool:
            nonlocal detail
            detail = upload_detail(status, body)
            return detail is not None

        raw = self._client.post_json_object(
            "/rpc/createLakehouseJob", payload, retry_policy=_retry_policy(deadline), accept_response=accept_uploads
        )
        if detail is not None:
            return file_uploads(detail)
        return raw

    def upload(
        self,
        instruction: FileUpload,
        files: PreparedFiles,
        deadline: float,
    ) -> None:
        snapshot = files.by_hash.get(instruction.sha256.lower())
        if snapshot is None:
            raise translate_invalid_response_error(operation="createLakehouseJob", reason="unknown file SHA-256")
        headers = _upload_headers(instruction, snapshot.size)
        if not isinstance(self._client, PresignedUploadClient):
            raise DataLensConfigurationError("Job uploads require an HTTP client with put_presigned support")
        status = self._client.put_presigned(
            instruction.url, headers=headers, content=_chunks(snapshot, deadline), timeout=remaining_time(deadline)
        )
        if not 200 <= status < 300:
            raise DataLensError(f"Job file upload failed with HTTP {status}")


def _upload_headers(instruction: FileUpload, size: int) -> dict[str, str]:
    try:
        url = urlsplit(instruction.url)
        valid = (
            url.scheme == "https"
            and url.hostname
            and url.username is None
            and not url.fragment
            and url.port != 0
            and not any(c.isspace() for c in instruction.url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise translate_invalid_response_error(operation="createLakehouseJob", reason="invalid HTTPS upload URL")
    headers = {key.lower(): value for key, value in instruction.headers.items()}
    if headers.setdefault("content-length", str(size)) != str(size) or "transfer-encoding" in headers:
        raise translate_invalid_response_error(operation="createLakehouseJob", reason="invalid signed file length")
    return headers


def _chunks(snapshot: Snapshot, deadline: float) -> Iterator[bytes]:
    with snapshot.file.open("rb") as source:
        while chunk := source.read(1 << 20):
            remaining_time(deadline)
            yield chunk


class LakehouseJobService(LakehouseJobOperations):
    def __init__(
        self,
        *,
        api: LakehouseJobAPI,
        lakehouse_operations: LakehouseOperationService,
        dto_module: LakehouseOperationReadDtoModule | None = None,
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
        config = read_config(spec.config)
        declarations = self._api.parse(config, deadline)
        with prepare_files(spec.config.parent, declarations, deadline) as files:
            payload = create_payload(spec, config, files.metadata)
            raw = self._submit(payload, files, deadline)
        if not wait:
            return self._operation(raw, self._operations)
        poller = self._operations.with_retry_policy(lambda: _retry_policy(deadline))
        return self._wait(self._operation(raw, poller), deadline)

    def _submit(
        self,
        payload: dict[str, object],
        files: PreparedFiles,
        deadline: float,
    ) -> dict[str, object]:
        result = self._api.create(payload, deadline)
        if isinstance(result, dict):
            return result
        for instruction in result:
            self._api.upload(instruction, files, deadline)
        result = self._api.create(payload, deadline)
        if isinstance(result, list):
            raise DataLensError("Lakehouse still requires files after upload")
        return result

    def _operation(
        self,
        raw: dict[str, object],
        operations: LakehouseOperationOperations,
    ) -> LakehouseOperation:
        try:
            operation = LakehouseOperationConverter.to_operation(
                raw, operations=operations, operation="createLakehouseJob", dto_module=self._dto_module
            )
        except ValidationError:
            raise translate_invalid_response_error(operation="createLakehouseJob", reason="invalid operation") from None
        if not operation.id.strip():
            raise translate_invalid_response_error(operation="createLakehouseJob", reason="missing operation ID")
        return operation

    def _wait(
        self,
        operation: LakehouseOperation,
        deadline: float,
    ) -> LakehouseOperation:
        timeout = max(0.0, deadline - time.monotonic())
        try:
            completed = operation.wait(timeout=timeout, poll_interval=1.0)
        except (DataLensTransportError, TimeoutError, RateLimitError, ServerError) as exc:
            last = exc.last_operation if isinstance(exc, DataLensOperationTimeoutError) else operation
            raise DataLensOperationTimeoutError(
                operation_id=last.id, timeout=timeout, last_operation=replace(last, _operations=self._operations)
            ) from exc
        except DataLensError as exc:
            raise LakehouseJobCreationError(
                replace(operation, _operations=self._operations), "Cannot check Job creation"
            ) from exc
        # A caller inspecting a failed operation may refresh it after the submission deadline.
        return replace(completed, _operations=self._operations)
