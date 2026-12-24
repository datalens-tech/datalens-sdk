from __future__ import annotations

import base64
import binascii
import time

from pydantic import ValidationError

from datalens_sdk.converter.screenshot import ScreenshotConverter, ScreenshotDtoModule
from datalens_sdk.domain.ports import ScreenshotOperations
from datalens_sdk.domain.screenshot import EntityScreenshot, ScreenshotRequest
from datalens_sdk.error_transformers import DATALENS_ERROR_TRANSFORMER
from datalens_sdk.errors import (
    DataLensAPIError,
    translate_dto_validation_error,
    translate_invalid_response_error,
)
from datalens_sdk.http import HTTPClientProtocol, RetryPolicy, _RenderPolicy, _screenshot_error_context

SCREENSHOT_OPERATIONS = {"chart": "getChartScreenshot", "dashboard": "getDashScreenshot"}
MIN_RATE_LIMIT_WAIT = 1.0
MIN_ATTEMPT_TIMEOUT = 1.0


def screenshot_retry_policy(timeout: float) -> RetryPolicy:
    """Only a confirmed rejection can precede another render attempt."""
    return _RenderPolicy(
        deadline=time.perf_counter() + timeout,
        total_timeout=timeout,
        request_timeout=timeout,
        retry_transport_errors=False,
        retryable_status_codes=frozenset(),
        minimum_wait=MIN_RATE_LIMIT_WAIT,
        reserve=MIN_ATTEMPT_TIMEOUT,
    )


class ScreenshotAPI:
    def __init__(self, client: HTTPClientProtocol) -> None:
        self._client = client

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
        policy = screenshot_retry_policy(request.timeout)
        if request.entity_kind == "chart":
            response = self._api.get_chart_screenshot(payload, retry_policy=policy)
        else:
            response = self._api.get_dash_screenshot(payload, retry_policy=policy)
        try:
            return ScreenshotConverter.to_data(response, dto_module=self._dto_module)
        except ValidationError as exc:
            raise translate_dto_validation_error(operation=operation, reason=str(exc)) from exc
