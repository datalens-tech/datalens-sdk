"""Lakehouse Job RPCs share the SDK session. Signed uploads bypass its credentials and hooks."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum
import json
import time
from typing import Protocol, runtime_checkable
from urllib.parse import urlsplit

import httpx

from datalens_sdk._job_deadline import remaining
from datalens_sdk._job_http_limits import (
    ResponseLimits,
    run_until,
    safe_id,
    safe_message,
    send_with_deadline,
)
from datalens_sdk.converter.lakehouse_job import FileUpload, file_uploads, upload_detail
from datalens_sdk.errors import (
    APIErrorContext,
    DataLensAPIError,
    DataLensConfigurationError,
    DataLensError,
    DataLensTransportError,
    InvalidResponseError,
    translate_invalid_response_error,
)
from datalens_sdk.http import (
    DEFAULT_RETRY_POLICY,
    DataLensHTTPClient,
    HTTPClientProtocol,
    HTTPConnection,
    ResponseAcceptancePredicate,
    RetryPolicy,
    retry_after_seconds,
)

_MAX_JOB_UPLOAD_RESPONSE = 16 << 20


class _JobRPC(Enum):
    PARSE = "parseLakehouseJobConfig"
    CREATE = "createLakehouseJob"
    POLL = "getLakehouseOperation"


@runtime_checkable
class PresignedUploadClient(Protocol):
    def put_presigned(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        content: Iterable[bytes],
        timeout: float,
    ) -> int: ...


@dataclass(frozen=True)
class _Request:
    rpc: _JobRPC
    payload: Mapping[str, object]
    deadline: float
    accept: ResponseAcceptancePredicate | None = None

    @property
    def path(self) -> str:
        return f"/rpc/{self.rpc.value}"


class LakehouseJobHTTPClient:
    def __init__(self, client: HTTPClientProtocol) -> None:
        self._client = client
        self._connection = client.connection if isinstance(client, DataLensHTTPClient) else None

    def parse(
        self,
        payload: Mapping[str, object],
        deadline: float,
    ) -> dict[str, object]:
        return self._rpc(_Request(_JobRPC.PARSE, payload, deadline))

    def _rpc(self, request: _Request) -> dict[str, object]:
        delay = 2.0 if request.rpc is _JobRPC.POLL else 1.0
        attempt = 1
        while True:
            try:
                return self._attempt(request, attempt)
            except (DataLensTransportError, DataLensAPIError) as exc:
                if request.rpc is _JobRPC.PARSE or not _retryable(exc):
                    raise self._failure(exc) from None
            time.sleep(min(delay, remaining(request.deadline)))
            delay = min(2 * delay, 10.0)
            attempt += 1

    def _attempt(
        self,
        request: _Request,
        attempt: int,
    ) -> dict[str, object]:
        try:
            if self._connection is None:
                return _operation_message(self._post(request), None)
            return self._send_rpc(self._connection, request, attempt)
        except (httpx.TransportError, httpx.DecodingError) as exc:
            raise DataLensTransportError(
                method="POST", url=request.path, attempts=attempt, reason=type(exc).__name__
            ) from None

    def _send_rpc(
        self,
        connection: HTTPConnection,
        request: _Request,
        attempt: int,
    ) -> dict[str, object]:
        response: httpx.Response | None = None

        def send(body: Mapping[str, object]) -> dict[str, object]:
            nonlocal response
            response = _send(connection.client, replace(request, payload=body))
            return _decode(request, response, attempt)

        with connection.use_sender(request.path, send):
            raw = self._post(request)
        return _operation_message(raw, response)

    def _post(self, request: _Request) -> dict[str, object]:
        policy = RetryPolicy(total_timeout=remaining(request.deadline))
        post = self._client.post_json if request.rpc is _JobRPC.PARSE else self._client.post_json_object
        raw = post(request.path, request.payload, retry_policy=policy, accept_response=request.accept)
        remaining(request.deadline)
        if not isinstance(raw, dict):
            raise translate_invalid_response_error(operation=request.rpc.value, reason="response root is not an object")
        return raw

    def _failure(self, error: DataLensTransportError | DataLensAPIError) -> Exception:
        if self._connection is None or isinstance(error, (InvalidResponseError, DataLensTransportError)):
            return error
        return self._connection.error_transformer.transform(error) or error

    def create(
        self,
        payload: dict[str, object],
        deadline: float,
    ) -> dict[str, object] | list[FileUpload]:
        uploads: list[FileUpload] = []

        def accept_uploads(status: int, body: object) -> bool:
            detail = upload_detail(status, body)
            if detail is None:
                return False
            uploads.extend(file_uploads(detail))
            return True

        raw = self._rpc(_Request(_JobRPC.CREATE, payload, deadline, accept=accept_uploads))
        return uploads or raw

    def poll(
        self,
        payload: Mapping[str, object],
        deadline: float,
    ) -> dict[str, object]:
        return self._rpc(_Request(_JobRPC.POLL, payload, deadline))

    def upload(
        self,
        instruction: FileUpload,
        *,
        name: str,
        size: int,
        content: Iterable[bytes],
        deadline: float,
    ) -> None:
        headers = _upload_headers(instruction, size)
        try:
            status = self._put(instruction.url, headers, content, deadline)
            remaining(deadline)
        except TimeoutError:
            raise
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, OSError):
            raise DataLensTransportError(
                method="PUT",
                url="<presigned URL>",
                attempts=1,
                reason=f"Cannot upload Job file {name!r} to Object Storage",
            ) from None
        if not 200 <= status < 300:
            raise DataLensError(f"Cannot upload Job file {name!r}: HTTP {status}")

    def _put(
        self,
        url: str,
        headers: Mapping[str, str],
        content: Iterable[bytes],
        deadline: float,
    ) -> int:
        if isinstance(self._client, PresignedUploadClient):
            return self._client.put_presigned(url, headers=headers, content=content, timeout=remaining(deadline))
        if self._connection is None:
            raise DataLensConfigurationError("Job uploads require an HTTP client with put_presigned support")
        request = httpx.Request(
            "PUT",
            url,
            headers=headers,
            content=content,
            extensions={"timeout": httpx.Timeout(remaining(deadline)).as_dict()},
        )
        transport = self._connection.transport
        return run_until(deadline, lambda: _send_upload(transport, request, deadline))


def _retryable(error: DataLensTransportError | DataLensAPIError) -> bool:
    if isinstance(error, DataLensTransportError):
        return True
    if isinstance(error, InvalidResponseError):
        return False
    status = error.context.status_code
    return status == 429 or 500 <= status < 600


def _send(client: httpx.Client, request: _Request) -> httpx.Response:
    limits = (
        ResponseLimits(request.deadline, _MAX_JOB_UPLOAD_RESPONSE)
        if request.rpc is _JobRPC.CREATE
        else ResponseLimits(request.deadline)
    )
    rpc = client.build_request(
        "POST",
        request.path,
        json=dict(request.payload),
        timeout=min(DEFAULT_RETRY_POLICY.request_timeout, remaining(request.deadline)),
        headers={"Accept-Encoding": "identity"},
    )
    return limits.receive(lambda: send_with_deadline(client, rpc, request.deadline), request.rpc.value)


def _decode(
    request: _Request,
    response: httpx.Response,
    attempt: int,
) -> dict[str, object]:
    try:
        raw = json.loads(response.content.decode("utf-8"), parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raw = None
    if not response.is_success:
        return _error_response(request, response, raw, attempt)
    if not isinstance(raw, dict):
        raise translate_invalid_response_error(
            operation=request.rpc.value,
            reason="expected a JSON object",
            request_url=str(response.request.url),
            request_id=response.headers.get("x-request-id"),
            attempts=attempt,
            response_status_code=response.status_code,
        )
    return raw


def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number: {value}")


def _operation_message(raw: dict[str, object], response: httpx.Response | None) -> dict[str, object]:
    error = raw.get("error")
    if not isinstance(error, dict) or not isinstance(error.get("message"), str):
        return raw
    # Without the HTTP request we cannot exclude a reflected credential.
    message = safe_message(response, error["message"]) if response is not None else ""
    return {**raw, "error": {**error, "message": message}}


def _error_response(
    request: _Request,
    response: httpx.Response,
    raw: object,
    attempt: int,
) -> dict[str, object]:
    body = raw if isinstance(raw, dict) else {}
    context = _error_context(response, body, attempt)
    if request.accept is not None:
        try:
            if request.accept(response.status_code, body):
                return body
        except InvalidResponseError as exc:
            raise InvalidResponseError(
                replace(
                    context,
                    status_code=exc.context.status_code,
                    code=exc.context.code,
                    message=exc.context.message,
                    response_status_code=response.status_code,
                )
            ) from None
    raise DataLensAPIError(context)


def _error_context(
    response: httpx.Response,
    body: Mapping[str, object],
    attempt: int,
) -> APIErrorContext:
    return APIErrorContext(
        status_code=response.status_code,
        code=safe_id(response, body.get("code")),
        message=safe_message(response, body.get("message")) or "Request failed",
        request_id=safe_id(response, body.get("requestId")) or response.headers.get("x-request-id"),
        request_method="POST",
        request_url=str(response.request.url),
        attempts=attempt,
        retry_after=retry_after_seconds(response.headers.get("retry-after")),
    )


def _upload_headers(instruction: FileUpload, size: int) -> dict[str, str]:
    _validate_upload_url(instruction.url)
    headers = {key.lower(): value for key, value in instruction.headers.items()}
    if headers.setdefault("content-length", str(size)) != str(size) or "transfer-encoding" in headers:
        raise translate_invalid_response_error(operation="createLakehouseJob", reason="invalid signed file length")
    return headers


def _validate_upload_url(value: str) -> None:
    try:
        url = urlsplit(value)
        valid = (
            url.scheme == "https"
            and url.hostname
            and url.username is None
            and not url.fragment
            and url.port != 0
            and not any(c.isspace() for c in value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise translate_invalid_response_error(operation="createLakehouseJob", reason="invalid HTTPS upload URL")


def _send_upload(
    transport: httpx.BaseTransport | None,
    request: httpx.Request,
    deadline: float,
) -> int:
    if transport is None:
        with httpx.HTTPTransport() as storage:
            return _send_upload(storage, request, deadline)
    request.extensions["timeout"] = httpx.Timeout(remaining(deadline)).as_dict()
    response = transport.handle_request(request)
    try:
        return response.status_code
    finally:
        response.close()
