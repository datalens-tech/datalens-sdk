"""Lakehouse Job RPCs share the SDK session. Signed uploads bypass its credentials and hooks."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum
import json
import time
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

import httpx

from datalens_sdk._lakehouse_job._deadline import remaining
from datalens_sdk._lakehouse_job._http_limits import (
    ResponseLimits,
    close_response,
    run_until,
    safe_id,
    safe_message,
    send_with_deadline,
)
from datalens_sdk.converter.lakehouse_job import FileUpload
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
    DataLensHTTPClient,
    HTTPClientProtocol,
    HTTPConnection,
    ResponseAcceptancePredicate,
    retry_after_seconds,
)


class JobRPC(Enum):
    GET = ("getLakehouseJob", None, None)
    LIST = ("listLakehouseJobs", None, None)
    PARSE = ("parseLakehouseJobConfig", None, None)
    CREATE = ("createLakehouseJob", 1.0, 16 << 20)

    def __init__(
        self,
        action: str,
        initial_retry_delay: float | None,
        upload_challenge_max_bytes: int | None,
    ) -> None:
        self.action = action
        self.initial_retry_delay = initial_retry_delay
        self.upload_challenge_max_bytes = upload_challenge_max_bytes


@dataclass(frozen=True)
class _JobRequest:
    rpc: JobRPC
    payload: Mapping[str, object]
    deadline: float
    accept: ResponseAcceptancePredicate | None = None

    @property
    def is_job_read(self) -> bool:
        return self.rpc in (JobRPC.GET, JobRPC.LIST)

    @property
    def path(self) -> str:
        return f"/rpc/{self.rpc.action}"


class LakehouseJobHTTPClient:
    def __init__(self, client: HTTPClientProtocol) -> None:
        self._connection = client.connection if isinstance(client, DataLensHTTPClient) else None

    @property
    def connection(self) -> HTTPConnection:
        if self._connection is None:
            raise DataLensConfigurationError(
                "Lakehouse Job requests require DataLensHTTPClient. Pass transport= to DataLensClientYC "
                "to customize HTTP requests."
            )
        return self._connection

    def call_rpc(
        self,
        rpc: JobRPC,
        payload: Mapping[str, object],
        deadline: float,
        *,
        accept: ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]:
        return self._call_with_retry(_JobRequest(rpc, payload, deadline, accept))

    def _call_with_retry(self, request: _JobRequest) -> dict[str, object]:
        delay = request.rpc.initial_retry_delay
        attempt = 1
        while True:
            try:
                return self._attempt(request, attempt)
            except (DataLensTransportError, DataLensAPIError) as exc:
                if delay is None or not self._retryable(exc):
                    raise self._failure(exc) from None
                retry_after = self._retry_after(exc)
                budget = remaining(request.deadline)
                if retry_after >= budget:
                    raise self._failure(exc) from None
            time.sleep(min(max(delay, retry_after), budget))
            delay = min(2 * delay, 10.0)
            attempt += 1

    def _attempt(
        self,
        request: _JobRequest,
        attempt: int,
    ) -> dict[str, object]:
        try:
            response = self._send(request)
        except (httpx.TransportError, httpx.DecodingError, OSError) as exc:
            if request.is_job_read:
                remaining(request.deadline)
            elif isinstance(exc, OSError):
                # Local failures (e.g. loading credentials) must not trigger submission retries.
                raise
            raise DataLensTransportError(
                method="POST", url=request.path, attempts=attempt, reason=type(exc).__name__
            ) from None
        raw = self._decode(request, response, attempt)
        # A complete operation received in time takes precedence over a timeout
        # during decoding. Waiting starts only when the caller requests it.
        if request.rpc is not JobRPC.CREATE or not response.is_success:
            remaining(request.deadline)
            return raw
        return self._operation_message(raw, response)

    def _send(self, request: _JobRequest) -> httpx.Response:
        client = self.connection.client
        limits = ResponseLimits(request.deadline, request.rpc.upload_challenge_max_bytes)
        headers = {"Accept-Encoding": "identity"}
        if request.is_job_read:
            headers["Accept"] = "application/json"
        rpc = client.build_request(
            "POST",
            request.path,
            json=dict(request.payload),
            timeout=remaining(request.deadline),
            headers=headers,
        )
        return limits.receive(lambda: send_with_deadline(client, rpc, request.deadline), request.rpc.action)

    def _decode(
        self,
        request: _JobRequest,
        response: httpx.Response,
        attempt: int,
    ) -> dict[str, object]:
        try:
            raw = json.loads(response.content.decode("utf-8"), parse_constant=self._reject_constant)
        except (ValueError, RecursionError):
            raw = None
        if not response.is_success:
            return self._error_response(request, response, raw, attempt)
        if not isinstance(raw, dict):
            raise translate_invalid_response_error(
                operation=request.rpc.action,
                reason="expected a JSON object",
                request_url=str(response.request.url),
                request_id=response.headers.get("x-request-id"),
                attempts=attempt,
                response_status_code=response.status_code,
            )
        return raw

    @staticmethod
    def _reject_constant(value: str) -> None:
        raise ValueError(f"Invalid JSON number: {value}")

    def _error_response(
        self,
        request: _JobRequest,
        response: httpx.Response,
        raw: object,
        attempt: int,
    ) -> dict[str, object]:
        body = raw if isinstance(raw, dict) else {}
        context = self._error_context(response, body, attempt)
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

    @staticmethod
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
            retry_after=retry_after_seconds(response.headers.get("retry-after"), allow_date=True),
        )

    @staticmethod
    def _operation_message(raw: dict[str, object], response: httpx.Response) -> dict[str, object]:
        error = raw.get("error")
        if not isinstance(error, dict) or not isinstance(error.get("message"), str):
            return raw
        message = safe_message(response, error["message"])
        return {**raw, "error": {**error, "message": message}}

    @staticmethod
    def _retryable(error: DataLensTransportError | DataLensAPIError) -> bool:
        if isinstance(error, DataLensTransportError):
            return True
        if isinstance(error, InvalidResponseError):
            return False
        status = error.context.status_code
        return status == 429 or 500 <= status < 600

    @staticmethod
    def _retry_after(error: DataLensTransportError | DataLensAPIError) -> float:
        if isinstance(error, DataLensAPIError) and error.context.status_code == 429:
            return error.context.retry_after or 0.0
        return 0.0

    def _failure(self, error: DataLensTransportError | DataLensAPIError) -> Exception:
        if isinstance(error, (InvalidResponseError, DataLensTransportError)):
            return error
        return self.connection.error_transformer.transform(error) or error

    def upload(
        self,
        instruction: FileUpload,
        *,
        name: str,
        size: int,
        content: Iterable[bytes],
        deadline: float,
    ) -> None:
        headers = self._upload_headers(instruction, size)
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

    def _upload_headers(
        self,
        instruction: FileUpload,
        size: int,
    ) -> dict[str, str]:
        self._validate_upload_url(instruction.url)
        headers = {"content-length": str(size)}
        for key, value in instruction.headers.items():
            name = key.lower()
            if name == "transfer-encoding" or (name == "content-length" and value != headers["content-length"]):
                raise translate_invalid_response_error(
                    operation="createLakehouseJob", reason="invalid signed file length"
                )
            headers[name] = value
        return headers

    @staticmethod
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

    def _put(
        self,
        url: str,
        headers: Mapping[str, str],
        content: Iterable[bytes],
        deadline: float,
    ) -> int:
        request = httpx.Request(
            "PUT",
            url,
            headers=headers,
            content=content,
            extensions={"timeout": httpx.Timeout(remaining(deadline)).as_dict()},
        )
        transport = self.connection.transport
        return run_until(deadline, lambda: _send_upload(transport, request, deadline))


def _send_upload(
    transport: httpx.BaseTransport | None,
    request: httpx.Request,
    deadline: float,
) -> int:
    if transport is None:
        # A regular Client logs the entire signed URL. Use a transport directly
        # and resolve the environment proxy for the storage host only.
        with httpx.HTTPTransport(proxy=_storage_proxy(request.url)) as storage:
            return _send_upload(storage, request, deadline)
    request.extensions["timeout"] = httpx.Timeout(remaining(deadline)).as_dict()
    response = transport.handle_request(request)
    try:
        return response.status_code
    finally:
        close_response(response)


def _storage_proxy(url: httpx.URL) -> str | None:
    proxies = getproxies()
    proxy = proxies.get("https") or proxies.get("all")
    if not proxy or proxy_bypass(url.netloc.decode("ascii")):
        return None
    return proxy if "://" in proxy else f"http://{proxy}"
