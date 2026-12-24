from __future__ import annotations

import base64
import binascii
import logging
import time

from pydantic import ValidationError

from datalens_sdk.converter.screenshot import ScreenshotConverter, ScreenshotDtoModule
from datalens_sdk.domain.ports import ScreenshotOperations
from datalens_sdk.domain.screenshot import EntityScreenshot, ScreenshotRequest
from datalens_sdk.error_transformers import DATALENS_ERROR_TRANSFORMER
from datalens_sdk.errors import (
    DataLensAPIError,
    RateLimitError,
    translate_dto_validation_error,
    translate_invalid_response_error,
)
from datalens_sdk.http import (
    DEFAULT_RETRY_POLICY,
    DataLensHTTPClient,
    HTTPClientProtocol,
    RetryPolicy,
    _AdmissionTimeout,
    _ScheduledPolicy,
    _screenshot_error_context,
)
from datalens_sdk.rate_limiter import _Admission

LOGGER = logging.getLogger(__name__)
SCREENSHOT_OPERATIONS = {"chart": "getChartScreenshot", "dashboard": "getDashScreenshot"}
MIN_RATE_LIMIT_WAIT = 1.0
MIN_ATTEMPT_TIMEOUT = 1.0


def screenshot_retry_policy(timeout: float) -> RetryPolicy:
    """Wait up to ``timeout`` seconds for one render; the transport never repeats it."""
    connect_timeout = DEFAULT_RETRY_POLICY.connect_timeout
    return RetryPolicy(
        total_timeout=timeout + connect_timeout,
        request_timeout=timeout,
        connect_timeout=connect_timeout,
        max_attempts=1,
    )


class ScreenshotAPI:
    def __init__(self, client: HTTPClientProtocol) -> None:
        self._client = client

    def _render_policy(self, timeout: float, window: _Admission) -> RetryPolicy | None:
        if isinstance(self._client, DataLensHTTPClient) and self._client._rate_limiter is not None:
            # One admission decision combines the render window and all shared waits.
            return _ScheduledPolicy(admission=window, request_timeout=timeout, total_timeout=timeout)
        # Injected clients and clients without a limiter rely on local scheduling.
        if window.not_before:
            now = time.perf_counter()
            if not window.allows(max(now, window.not_before)):
                return None
            if window.not_before > now:
                time.sleep(window.not_before - now)
            now = time.perf_counter()
            if not window.allows(now):
                return None
            timeout = window.deadline - now
        return screenshot_retry_policy(timeout)

    def get_chart_screenshot(self, payload: dict[str, object], *, retry_policy: RetryPolicy) -> dict[str, object]:
        return self._post("/rpc/getChartScreenshot", payload, retry_policy=retry_policy)

    def get_dash_screenshot(self, payload: dict[str, object], *, retry_policy: RetryPolicy) -> dict[str, object]:
        return self._post("/rpc/getDashScreenshot", payload, retry_policy=retry_policy)

    def _post(self, path: str, payload: dict[str, object], *, retry_policy: RetryPolicy) -> dict[str, object]:
        response = self._client.post_json_object(path, payload, retry_policy=retry_policy)
        # An injected HTTP client can return the envelope without response headers.
        context = _screenshot_error_context(response)
        if context is not None:
            error = DataLensAPIError(context)
            raise DATALENS_ERROR_TRANSFORMER.transform(error) or error
        return response


class ScreenshotService(ScreenshotOperations):
    def __init__(self, *, api: ScreenshotAPI, dto_module: ScreenshotDtoModule | None = None) -> None:
        self._api = api
        self._dto_module = dto_module

    def get_screenshot(self, request: ScreenshotRequest) -> EntityScreenshot:
        operation = SCREENSHOT_OPERATIONS[request.entity_kind]
        data = self.__request_data(request, s3=False)
        try:
            image = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise translate_invalid_response_error(operation=operation, reason="data is not valid base64") from exc
        return EntityScreenshot(
            image=image,
            width=request.width,
            height=request.height,
            params=request.params,
            entity_id=request.entity_id,
            _request=request,
            _operations=self,
        )

    def get_screenshot_url(self, request: ScreenshotRequest) -> str:
        return self.__request_data(request, s3=True)

    def __request_data(self, request: ScreenshotRequest, *, s3: bool) -> str:
        operation = SCREENSHOT_OPERATIONS[request.entity_kind]
        try:
            payload = ScreenshotConverter.from_domain_request(request, s3=s3, dto_module=self._dto_module).to_payload()
        except ValidationError as exc:
            raise translate_dto_validation_error(operation=operation, reason=str(exc)) from exc
        response = self.__post_within_rate_limit(request, payload, operation=operation)
        try:
            return ScreenshotConverter.to_data(response, dto_module=self._dto_module)
        except ValidationError as exc:
            raise translate_dto_validation_error(operation=operation, reason=str(exc)) from exc

    def __post_within_rate_limit(
        self, request: ScreenshotRequest, payload: dict[str, object], *, operation: str
    ) -> dict[str, object]:
        """Send the render request; a 429 is waited out by its Retry-After while ``timeout`` allows.

        A rate-limited request never started a render, so sending it again is safe.
        Any other failure is raised at once. When the wait leaves less than
        ``MIN_ATTEMPT_TIMEOUT`` for the next attempt, the rate-limit error is raised.
        """
        window = _Admission(time.perf_counter() + request.timeout)
        last_rejection: RateLimitError | None = None
        while True:
            retry_policy = self._api._render_policy(request.timeout, window)
            if retry_policy is None:
                assert last_rejection is not None
                raise last_rejection
            try:
                if request.entity_kind == "chart":
                    return self._api.get_chart_screenshot(payload, retry_policy=retry_policy)
                return self._api.get_dash_screenshot(payload, retry_policy=retry_policy)
            except _AdmissionTimeout as exc:
                if last_rejection is not None and exc.attempts == 0:
                    raise last_rejection from exc
                raise
            except RateLimitError as error:
                retry_after = error.context.retry_after
                if retry_after is None:
                    raise
                last_rejection = error
                received_at = error.context.retry_after_received_at
                if received_at is None:
                    received_at = time.perf_counter()
                window = _Admission(
                    deadline=window.deadline,
                    not_before=received_at + max(retry_after, MIN_RATE_LIMIT_WAIT),
                    reserve=MIN_ATTEMPT_TIMEOUT,
                )
                LOGGER.debug(
                    "Screenshot rejected before rendering: operation=%s request_id=%s retry_after=%s",
                    operation,
                    error.context.request_id,
                    retry_after,
                )
