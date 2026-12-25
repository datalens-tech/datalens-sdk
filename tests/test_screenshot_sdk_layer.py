from __future__ import annotations

import base64
from collections.abc import Generator, Mapping
import json
from pathlib import Path
import time
from types import SimpleNamespace
from typing import cast

import httpx
import pytest

import datalens_sdk as dl
from datalens_sdk.api.screenshot import ScreenshotAPI, ScreenshotService
from datalens_sdk.converter.screenshot import ScreenshotConverter, ScreenshotDtoModule
from datalens_sdk.domain.screenshot import ScreenshotRequest
from datalens_sdk.http import DataLensHTTPClient, HTTPClientProtocol, RetryPolicy

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + bytes(range(32))
PNG_BASE64 = base64.b64encode(PNG_BYTES).decode()
S3_URL = "https://storage.example.test/screenshots/file.png"
ClientClass = type[dl.DataLensClientYC] | type[dl.DataLensClientEnterprise]
CLIENT_CLASSES: list[ClientClass] = [dl.DataLensClientYC, dl.DataLensClientEnterprise]


class RecordedTransport:
    def __init__(self, routes: dict[str, list[httpx.Response] | httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self._routes = {
            path: list(response) if isinstance(response, list) else [response] for path, response in routes.items()
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        responses = self._routes.get(request.url.path)
        if not responses:
            return httpx.Response(404, json={"code": "NOT_FOUND", "message": f"Unexpected {request.url.path}"})
        response = responses.pop(0)
        response.request = request
        return response

    def calls(self, path: str) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.path == path]

    def bodies(self, path: str) -> list[dict[str, object]]:
        result: list[dict[str, object]] = []
        for request in self.calls(path):
            body: object = json.loads(request.content.decode())
            assert isinstance(body, dict)
            result.append(cast(dict[str, object], body))
        return result


def chart_entry() -> dict[str, object]:
    return {
        "entryId": "chart-1",
        "type": "d3_ql_node",
        "revId": "rev-chart",
        "savedId": "rev-chart",
        "publishedId": "rev-chart",
        "data": {
            "chartType": "sql",
            "type": "ql",
            "version": "7",
            "connection": {"entryId": "c1", "type": "ch_over_yt", "dataExportForbidden": False},
            "queryValue": "SELECT 1",
            "params": [],
            "queries": [],
            "order": None,
            "colors": [],
            "labels": [],
            "shapes": [],
            "tooltips": [],
            "colorsConfig": {},
            "shapesConfig": {},
            "extraSettings": {},
            "geopointsConfig": {},
            "visualization": {"id": "line", "type": "line", "placeholders": []},
        },
        "name": "Sales chart",
        "key": "/Users/me/Sales chart",
    }


def dashboard_entry() -> dict[str, object]:
    return {
        "version": 2,
        "entryId": "dash-1",
        "scope": "dash",
        "type": "",
        "key": "/Users/me/Sales dash",
        "revId": "rev-dash",
        "savedId": "rev-dash",
        "publishedId": "pub-dash",
        "data": {
            "tabs": [
                {"id": "tab-1", "title": "Overview", "items": [{"id": "i1", "type": "widget", "data": {"tabs": []}}]},
                {"id": "tab-2", "title": "Details", "items": [{"id": "i2", "type": "widget", "data": {"tabs": []}}]},
            ],
            "settings": {"globalParams": {"Region": []}},
        },
    }


def screenshot_routes(
    route: str, screenshots: list[httpx.Response] | httpx.Response
) -> dict[str, list[httpx.Response] | httpx.Response]:
    return {
        "/rpc/getQLChart": httpx.Response(200, json=chart_entry()),
        "/rpc/getDashboard": httpx.Response(200, json={"entry": dashboard_entry()}),
        route: screenshots,
    }


def make_client(
    recorder: RecordedTransport, client_cls: ClientClass = dl.DataLensClientYC
) -> dl.DataLensClientYC | dl.DataLensClientEnterprise:
    return client_cls(auth=None, base_url="http://test", transport=httpx.MockTransport(recorder.handler))


def test_converter_merges_params_with_sdk_owned_view_revision_tab_and_state() -> None:
    request = ScreenshotRequest.create(
        entity_kind="dashboard",
        entity_id="dash-1",
        params={"City": ["Moscow", "Kazan"], "Year": "2026"},
        rev_id="rev-2",
        tab="tab-2",
        state="a1b2c3",
    )

    assert ScreenshotConverter.query_params(request) == {
        "City": ["Moscow", "Kazan"],
        "Year": "2026",
        "_embedded": "1",
        "revId": "rev-2",
        "tab": "tab-2",
        "state": "a1b2c3",
    }


def test_converter_always_renders_the_embedded_page_without_chart_controls() -> None:
    chart_request = ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1", params={"tab": "sales"})
    dashboard_request = ScreenshotRequest.create(entity_kind="dashboard", entity_id="dash-1")

    assert ScreenshotConverter.query_params(chart_request) == {"tab": "sales", "_embedded": "1", "_no_controls": "1"}
    assert ScreenshotConverter.query_params(dashboard_request) == {"_embedded": "1"}


def test_converter_maps_view_arguments_to_page_parameters() -> None:
    chart_request = ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1", theme="light")
    dashboard_request = ScreenshotRequest.create(
        entity_kind="dashboard", entity_id="dash-1", theme="dark", show_title=False, show_tabs=False
    )

    assert ScreenshotConverter.query_params(chart_request) == {
        "_embedded": "1",
        "_no_controls": "1",
        "_theme": "light",
    }
    assert ScreenshotConverter.query_params(dashboard_request) == {
        "_embedded": "1",
        "_theme": "dark",
        "_no_title": "1",
        "_no_tabs": "1",
    }


@pytest.mark.parametrize("client_cls", CLIENT_CLASSES)
def test_chart_screenshot_requests_inline_png_of_the_loaded_revision(client_cls: ClientClass) -> None:
    recorder = RecordedTransport(
        screenshot_routes("/rpc/getChartScreenshot", httpx.Response(200, json={"data": PNG_BASE64, "future": 1}))
    )
    chart = make_client(recorder, client_cls).get.ql_chart(by_id="chart-1")

    screenshot = chart.screenshot(params={"City": ["Moscow", "Kazan"], "Year": "2026"})

    assert recorder.bodies("/rpc/getChartScreenshot") == [
        {
            "chartId": "chart-1",
            "type": "png",
            "base64": True,
            "width": 1024,
            "height": 768,
            "queryParams": {
                "City": ["Moscow", "Kazan"],
                "Year": "2026",
                "_embedded": "1",
                "_no_controls": "1",
                "revId": "rev-chart",
            },
        }
    ]
    assert screenshot.image == PNG_BYTES
    assert (screenshot.width, screenshot.height, screenshot.entity_id) == (1024, 768, "chart-1")
    assert screenshot.params == {"City": ("Moscow", "Kazan"), "Year": "2026"}


@pytest.mark.parametrize("client_cls", CLIENT_CLASSES)
def test_dashboard_screenshot_sends_embedded_full_page_view_tab_state_and_revision(client_cls: ClientClass) -> None:
    recorder = RecordedTransport(
        screenshot_routes("/rpc/getDashScreenshot", [httpx.Response(200, json={"data": PNG_BASE64})] * 3)
    )
    dashboard = make_client(recorder, client_cls).get.dashboard(by_id="dash-1")

    default_screenshot = dashboard.screenshot()
    styled_screenshot = dashboard.screenshot(
        width=1600,
        tab="tab-2",
        state="a1b2c3",
        theme="dark",
        show_title=False,
        show_tabs=False,
        params={"Region": "East"},
    )
    dashboard.screenshot(height=900)

    assert recorder.bodies("/rpc/getDashScreenshot") == [
        {
            "dashId": "dash-1",
            "type": "png",
            "base64": True,
            "width": 1280,
            "fullPage": True,
            "queryParams": {"_embedded": "1", "revId": "rev-dash"},
        },
        {
            "dashId": "dash-1",
            "type": "png",
            "base64": True,
            "width": 1600,
            "fullPage": True,
            "queryParams": {
                "Region": "East",
                "_embedded": "1",
                "_theme": "dark",
                "_no_title": "1",
                "_no_tabs": "1",
                "revId": "rev-dash",
                "tab": "tab-2",
                "state": "a1b2c3",
            },
        },
        {
            "dashId": "dash-1",
            "type": "png",
            "base64": True,
            "width": 1280,
            "height": 900,
            "fullPage": False,
            "queryParams": {"_embedded": "1", "revId": "rev-dash"},
        },
    ]
    assert (default_screenshot.width, default_screenshot.height) == (1280, None)
    assert (styled_screenshot.width, styled_screenshot.height) == (1600, None)
    assert styled_screenshot.image == PNG_BYTES


def test_screenshot_save_writes_the_decoded_png(tmp_path: Path) -> None:
    recorder = RecordedTransport(
        screenshot_routes("/rpc/getChartScreenshot", httpx.Response(200, json={"data": PNG_BASE64}))
    )
    chart = make_client(recorder).get.ql_chart(by_id="chart-1")

    saved = chart.screenshot().save(tmp_path / "out" / "chart.png")

    assert saved.read_bytes() == PNG_BYTES


def test_temp_s3_url_repeats_the_request_with_s3_upload_instead_of_base64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "perf_counter", lambda: 0.0)
    recorder = RecordedTransport(
        screenshot_routes(
            "/rpc/getDashScreenshot",
            [httpx.Response(200, json={"data": PNG_BASE64}), httpx.Response(200, json={"data": S3_URL})],
        )
    )
    dashboard = make_client(recorder).get.dashboard(by_id="dash-1")
    screenshot = dashboard.screenshot(width=1280, height=900, tab="tab-1", params={"Region": "East"}, timeout=45)

    url = screenshot.get_temp_s3_url()

    inline_body, s3_body = recorder.bodies("/rpc/getDashScreenshot")
    shared = {
        "dashId": "dash-1",
        "type": "png",
        "width": 1280,
        "height": 900,
        "fullPage": False,
        "queryParams": {"Region": "East", "_embedded": "1", "revId": "rev-dash", "tab": "tab-1"},
    }
    assert inline_body == {**shared, "base64": True}
    assert s3_body == {**shared, "s3": True}
    assert url == S3_URL
    assert screenshot.image == PNG_BYTES
    timeouts = [request.extensions["timeout"]["read"] for request in recorder.calls("/rpc/getDashScreenshot")]
    assert timeouts == [45, 45]


def test_screenshot_timeout_is_applied_and_a_failed_render_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "perf_counter", lambda: 0.0)
    recorder = RecordedTransport(
        screenshot_routes(
            "/rpc/getChartScreenshot",
            [httpx.Response(503, json={"code": "UNAVAILABLE", "message": "render failed"})] * 3,
        )
    )
    chart = make_client(recorder).get.ql_chart(by_id="chart-1")

    with pytest.raises(dl.ServerError):
        chart.screenshot(timeout=7)

    (request,) = recorder.calls("/rpc/getChartScreenshot")
    assert request.extensions["timeout"]["read"] == 7


def test_default_screenshot_timeout_is_longer_than_the_default_request_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "perf_counter", lambda: 0.0)
    recorder = RecordedTransport(
        screenshot_routes("/rpc/getChartScreenshot", httpx.Response(200, json={"data": PNG_BASE64}))
    )
    chart = make_client(recorder).get.ql_chart(by_id="chart-1")

    chart.screenshot()

    (request,) = recorder.calls("/rpc/getChartScreenshot")
    assert request.extensions["timeout"]["read"] == 120


@pytest.mark.parametrize("delay", [4.0, 5.0])
def test_first_render_uses_remaining_budget_after_forwarding(monkeypatch: pytest.MonkeyPatch, delay: float) -> None:
    now = 0.0
    monkeypatch.setattr(time, "perf_counter", lambda: now)
    path = "/rpc/getChartScreenshot"
    recorder = RecordedTransport({path: httpx.Response(200, json={"data": PNG_BASE64})})

    def cap_connect(event: httpx.Request | httpx.Response) -> None:
        nonlocal now
        assert isinstance(event, httpx.Request)
        now += 1
        event.extensions["timeout"]["connect"] = 0.25

    def forward(path: str, body: dict[str, object], *, retry_policy: RetryPolicy) -> dict[str, object]:
        nonlocal now
        now += delay - 1
        return native.post_json_object(path, body, retry_policy=retry_policy)

    with DataLensHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://test",
        transport=httpx.MockTransport(recorder.handler),
        event_hooks={"request": [cap_connect]},
    ) as native:
        wrapper = cast(HTTPClientProtocol, SimpleNamespace(post_json_object=forward))
        service = ScreenshotService(api=ScreenshotAPI(wrapper))
        request = ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1", timeout=5)
        if delay == 5:
            with pytest.raises(dl.DataLensTransportError) as error:
                service.get_screenshot(request)
            assert error.value.attempts == 0
            assert recorder.requests == []
        else:
            assert service.get_screenshot(request).image == PNG_BYTES
            (sent,) = recorder.calls(path)
            assert sent.extensions["timeout"] == {"connect": 0.25, "read": 1.0, "write": 1.0, "pool": 1.0}


@pytest.mark.parametrize("route", ["/rpc/getChartScreenshot", "/rpc/getDashScreenshot"])
@pytest.mark.parametrize(
    ("status", "exception_type"),
    [(302, dl.DataLensAPIError), (403.0, dl.ForbiddenError)],
)
def test_screenshot_preserves_api_error_in_successful_http_response(
    route: str, status: int | float, exception_type: type[dl.DataLensAPIError]
) -> None:
    response = httpx.Response(
        200,
        json={"status": status, "code": "ERR.RENDER", "message": "render failed"},
        headers={"x-request-id": "render-request-1"},
    )
    recorder = RecordedTransport(screenshot_routes(route, response))
    client = make_client(recorder)

    entity = (
        client.get.ql_chart(by_id="chart-1")
        if route == "/rpc/getChartScreenshot"
        else client.get.dashboard(by_id="dash-1")
    )

    with pytest.raises(exception_type) as raised:
        entity.screenshot()

    assert type(raised.value) is exception_type
    context = raised.value.context
    assert context.status_code == int(status)
    assert context.code == "ERR.RENDER"
    assert context.message == "render failed"
    assert context.request_id == "render-request-1"
    assert context.request_method == "POST"
    assert context.request_url == f"http://test{route}"
    assert context.attempts == 1
    assert len(recorder.calls(route)) == 1


def test_screenshot_preserves_api_error_from_injected_client_without_headers() -> None:
    def post_json_object(path: str, body: dict[str, object], *, retry_policy: RetryPolicy) -> dict[str, object]:
        assert path == "/rpc/getChartScreenshot"
        return {"status": 404, "code": "ERR.RENDER_NOT_FOUND", "message": "chart missing"}

    http = cast(HTTPClientProtocol, SimpleNamespace(post_json_object=post_json_object))
    service = ScreenshotService(api=ScreenshotAPI(http))
    request = ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1")

    with pytest.raises(dl.NotFoundError) as raised:
        service.get_screenshot(request)

    context = raised.value.context
    assert context.status_code == 404
    assert context.code == "ERR.RENDER_NOT_FOUND"
    assert context.message == "chart missing"
    assert context.request_id is None


@pytest.mark.parametrize(
    ("response", "error"),
    [
        ({}, dl.DTOValidationError),
        ({"data": 123}, dl.DTOValidationError),
        ({"status": 403, "message": "missing code"}, dl.DTOValidationError),
        ({"status": True, "code": "ERR.RENDER", "message": "invalid status"}, dl.DTOValidationError),
        ({"status": 403.5, "code": "ERR.RENDER", "message": "invalid status"}, dl.DTOValidationError),
        ({"data": "not base64 !!"}, dl.InvalidResponseError),
    ],
)
def test_screenshot_rejects_invalid_responses(response: dict[str, object], error: type[Exception]) -> None:
    recorder = RecordedTransport(screenshot_routes("/rpc/getChartScreenshot", httpx.Response(200, json=response)))
    chart = make_client(recorder).get.ql_chart(by_id="chart-1")

    with pytest.raises(error, match="getChartScreenshot"):
        chart.screenshot()


def test_screenshot_validates_arguments_before_http() -> None:
    recorder = RecordedTransport(screenshot_routes("/rpc/getDashScreenshot", httpx.Response(200, json={})))
    dashboard = make_client(recorder).get.dashboard(by_id="dash-1")

    with pytest.raises(dl.DataLensValidationError, match="'tab' is set by the SDK"):
        dashboard.screenshot(params={"tab": "tab-2"})
    with pytest.raises(dl.DataLensValidationError, match="'revId' is set by the SDK"):
        dashboard.screenshot(params={"revId": "rev-old"})
    with pytest.raises(dl.DataLensValidationError, match="width must be between 1 and 6000"):
        dashboard.screenshot(width=7000)
    with pytest.raises(dl.DataLensValidationError, match="'_embedded' is a page view setting owned by the SDK"):
        dashboard.screenshot(params={"_embedded": "0"})
    with pytest.raises(dl.DataLensValidationError, match="Unknown dashboard tab id 'Details'"):
        dashboard.screenshot(tab="Details")
    with pytest.raises(dl.DataLensValidationError, match=r"do not declare parameters \['Segment'\]"):
        dashboard.screenshot(params={"Region": "East", "Segment": "Consumer"})
    assert recorder.calls("/rpc/getDashScreenshot") == []


def test_screenshot_is_not_supported_when_the_generated_contract_has_no_screenshot_dtos() -> None:
    recorder = RecordedTransport({})
    http = DataLensHTTPClient(
        installation="custom",
        sdk_version="test",
        base_url="http://test",
        transport=httpx.MockTransport(recorder.handler),
    )
    service = ScreenshotService(api=ScreenshotAPI(http), dto_module=cast(ScreenshotDtoModule, object()))
    request = ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1")

    with pytest.raises(dl.NotSupportedError, match="Screenshots are not part of the API contract"):
        service.get_screenshot(request)
    with pytest.raises(dl.NotSupportedError, match="Screenshots are not part of the API contract"):
        service.get_screenshot_url(request)
    assert recorder.requests == []


def rate_limited(retry_after: str | None, *, wrapped: bool = False) -> httpx.Response:
    headers = {} if retry_after is None else {"retry-after": retry_after}
    message = "Too many requests, please try again later."
    if wrapped:
        return httpx.Response(200, headers=headers, json={"status": 429, "code": "ERR.RATE_LIMIT", "message": message})
    return httpx.Response(429, headers=headers, json={"message": message})


@pytest.mark.parametrize("client_kind", ["native", "composition", "subclass"])
@pytest.mark.parametrize("scenario", ["initial_pause", "retry_pause", "allowed_retry"])
def test_screenshot_admission_keeps_the_deadline_through_delegation(
    monkeypatch: pytest.MonkeyPatch, client_kind: str, scenario: str
) -> None:
    now = 0.0
    sends: list[float] = []

    def advance(seconds: float) -> None:
        nonlocal now
        now += seconds

    class Forwarder:
        def __init__(self, client: DataLensHTTPClient) -> None:
            self.post_json = client.post_json
            self.post_json_object = client.post_json_object

    class Subclass(DataLensHTTPClient):
        def post_json_object(
            self,
            path: str,
            body: Mapping[str, object],
            *,
            retry_policy: RetryPolicy = dl.DEFAULT_RETRY_POLICY,
            accept_response: dl.ResponseAcceptancePredicate | None = None,
        ) -> dict[str, object]:
            return super().post_json_object(path, body, retry_policy=retry_policy, accept_response=accept_response)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rpc/other":
            return httpx.Response(200, headers={"RateLimit-Remaining": "0", "RateLimit-Reset": "10"}, json={})
        sends.append(now)
        if len(sends) == 1:
            reset = "1" if scenario == "allowed_retry" else "10"
            return httpx.Response(429, headers={"Retry-After": "1", "RateLimit-Reset": reset, "x-request-id": "render"})
        return httpx.Response(200, json={"data": PNG_BASE64})

    monkeypatch.setattr(time, "perf_counter", lambda: now)
    monkeypatch.setattr(time, "sleep", advance)
    client_cls = Subclass if client_kind == "subclass" else DataLensHTTPClient
    with client_cls(
        installation="yacloud",
        sdk_version="test",
        base_url="https://test",
        rate_limiter=dl.RateLimiter(max_rps=8),
        transport=httpx.MockTransport(handle),
    ) as native:
        client: HTTPClientProtocol = Forwarder(native) if client_kind == "composition" else native
        service = ScreenshotService(api=ScreenshotAPI(client))
        request = ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1", timeout=2)
        if scenario == "initial_pause":
            native.post_json("/rpc/other", {})
            with pytest.raises(dl.DataLensTransportError) as skipped:
                service.get_screenshot(request)
            assert skipped.value.attempts == 0
            assert sends == []
            assert now == 0
        elif scenario == "retry_pause":
            with pytest.raises(dl.RateLimitError) as rejected:
                service.get_screenshot(request)
            assert rejected.value.context.request_id == "render"
            assert sends == [0]
            assert now == 0
        else:
            assert service.get_screenshot(request).image == PNG_BYTES
            assert sends == [0, 1]


@pytest.mark.parametrize("retry_after", ["1", "Thu, 01 Jan 1970 00:00:01 GMT"])
def test_nested_rate_limit_from_error_transformer_never_replays_a_render(
    monkeypatch: pytest.MonkeyPatch, retry_after: str
) -> None:
    monkeypatch.setattr(time, "time", lambda: 0.0)
    monkeypatch.setattr(time, "sleep", lambda delay: pytest.fail("unexpected retry"))
    path = "/rpc/getChartScreenshot"
    outer = RecordedTransport({path: httpx.Response(503)})
    inner = RecordedTransport({path: rate_limited(retry_after)})

    class Transformer:
        def transform(self, exception: dl.DataLensAPIError) -> None:
            assert exception.context.status_code == 503
            # Even an identical URL can refer to a different render.
            nested.post_json(path, {"chartId": "chart-2"})

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://test",
            transport=httpx.MockTransport(inner.handler),
        ) as nested,
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://test",
            transport=httpx.MockTransport(outer.handler),
            error_transformer=Transformer(),
        ) as client,
        pytest.raises(dl.RateLimitError) as raised,
    ):
        ScreenshotService(api=ScreenshotAPI(client)).get_screenshot(
            ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1")
        )
    assert raised.value.context.retry_after == 1
    assert len(outer.calls(path)) == 1
    assert inner.bodies(path) == [{"chartId": "chart-2"}]


def test_auxiliary_auth_response_cannot_replay_a_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda delay: pytest.fail("unexpected retry"))
    path = "/rpc/getChartScreenshot"
    calls: list[str] = []

    class Auth(httpx.Auth):
        def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
            yield request
            yield httpx.Request("POST", "https://auth.test/check")

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == path:
            return httpx.Response(200, json={"data": PNG_BASE64})
        return rate_limited("1")

    with (
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://test",
            auth=Auth(),
            transport=httpx.MockTransport(handle),
        ) as client,
        pytest.raises(dl.RateLimitError),
    ):
        ScreenshotService(api=ScreenshotAPI(client)).get_screenshot(
            ScreenshotRequest.create(entity_kind="chart", entity_id="a")
        )
    assert calls == [path, "/check"]


def test_injected_rate_limit_error_alone_never_replays_a_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda delay: pytest.fail("unexpected retry"))
    error = dl.RateLimitError(dl.APIErrorContext(429, None, "rejected", retry_after=1))
    paths: list[str] = []

    def post_json_object(path: str, body: dict[str, object], *, retry_policy: RetryPolicy) -> dict[str, object]:
        paths.append(path)
        raise error

    http = cast(HTTPClientProtocol, SimpleNamespace(post_json_object=post_json_object))
    with pytest.raises(dl.RateLimitError) as raised:
        ScreenshotService(api=ScreenshotAPI(http)).get_screenshot(
            ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1")
        )
    assert raised.value is error
    assert paths == ["/rpc/getChartScreenshot"]


def test_nested_rate_limit_from_response_hook_never_replays_a_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda delay: pytest.fail("unexpected retry"))
    paths: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/rpc/nested":
            return httpx.Response(429, headers={"Retry-After": "1", "x-request-id": "nested"})
        return httpx.Response(200, json={"data": PNG_BASE64})

    def hook(response: httpx.Request | httpx.Response) -> None:
        nested.post_json("/rpc/nested", {})

    with (
        DataLensHTTPClient(
            installation="yacloud", sdk_version="test", base_url="https://test", transport=httpx.MockTransport(handle)
        ) as nested,
        DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://test",
            transport=httpx.MockTransport(handle),
            event_hooks={"response": [hook]},
        ) as client,
        pytest.raises(dl.RateLimitError) as raised,
    ):
        ScreenshotService(api=ScreenshotAPI(client)).get_screenshot(
            ScreenshotRequest.create(entity_kind="chart", entity_id="chart-1")
        )
    assert paths == ["/rpc/getChartScreenshot", "/rpc/nested"]
    assert raised.value.context.request_id == "nested"


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(("retry_after", "expected_wait"), [("7", 7.0), ("0", 1.0)])
def test_screenshot_waits_out_the_rate_limit_named_by_the_server(
    monkeypatch: pytest.MonkeyPatch, retry_after: str, expected_wait: float, wrapped: bool
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "perf_counter", lambda: 0.0)
    monkeypatch.setattr(time, "sleep", sleeps.append)
    recorder = RecordedTransport(
        screenshot_routes(
            "/rpc/getChartScreenshot",
            [rate_limited(retry_after, wrapped=wrapped), httpx.Response(200, json={"data": PNG_BASE64})],
        )
    )
    chart = make_client(recorder).get.ql_chart(by_id="chart-1")

    screenshot = chart.screenshot()

    assert screenshot.image == PNG_BYTES
    assert sleeps == [expected_wait]
    first, second = recorder.bodies("/rpc/getChartScreenshot")
    assert first == second


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("retry_after", ["4", "Thu, 01 Jan 1970 00:00:04 GMT"])
@pytest.mark.parametrize(("hook_delay", "expected_sleeps"), [(2.0, [2.0]), (4.5, [])])
def test_screenshot_retry_after_counts_time_since_headers(
    monkeypatch: pytest.MonkeyPatch,
    wrapped: bool,
    retry_after: str,
    hook_delay: float,
    expected_sleeps: list[float],
) -> None:
    now = 0.0
    sleeps: list[float] = []
    path = "/rpc/getChartScreenshot"
    recorder = RecordedTransport(
        screenshot_routes(
            path, [rate_limited(retry_after, wrapped=wrapped), httpx.Response(200, json={"data": PNG_BASE64})]
        )
    )

    def on_response(response: httpx.Request | httpx.Response) -> None:
        nonlocal now
        if len(recorder.calls(path)) == 1:
            now += hook_delay

    def sleep(delay: float) -> None:
        nonlocal now
        sleeps.append(delay)
        now += delay

    monkeypatch.setattr(time, "perf_counter", lambda: now)
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(time, "sleep", sleep)
    with dl.DataLensClientYC(
        auth=None, transport=httpx.MockTransport(recorder.handler), event_hooks={"response": [on_response]}
    ) as client:
        screenshot = client.get.ql_chart(by_id="chart-1").screenshot(timeout=6)

    assert screenshot.image == PNG_BYTES
    assert sleeps == expected_sleeps
    first, second = recorder.calls(path)
    assert first.content == second.content
    assert second.extensions["timeout"]["read"] == 6 - max(hook_delay, 4)


def test_temp_s3_url_waits_out_the_rate_limit_too(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "perf_counter", lambda: 0.0)
    monkeypatch.setattr(time, "sleep", sleeps.append)
    recorder = RecordedTransport(
        screenshot_routes(
            "/rpc/getChartScreenshot",
            [
                httpx.Response(200, json={"data": PNG_BASE64}),
                rate_limited("53"),
                httpx.Response(200, json={"data": S3_URL}),
            ],
        )
    )
    chart = make_client(recorder).get.ql_chart(by_id="chart-1")

    assert chart.screenshot().get_temp_s3_url() == S3_URL
    assert sleeps == [53.0]


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(
    ("retry_after", "expected_retry_after"),
    [(None, None), ("soon", None), ("500", 500.0), ("29.5", 29.5)],
)
def test_screenshot_raises_rate_limit_error_when_the_wait_is_unknown_or_leaves_no_time_for_the_request(
    monkeypatch: pytest.MonkeyPatch, retry_after: str | None, expected_retry_after: float | None, wrapped: bool
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    recorder = RecordedTransport(
        screenshot_routes(
            "/rpc/getDashScreenshot",
            [rate_limited(retry_after, wrapped=wrapped), httpx.Response(200, json={"data": PNG_BASE64})],
        )
    )
    dashboard = make_client(recorder).get.dashboard(by_id="dash-1")

    with pytest.raises(dl.RateLimitError) as raised:
        dashboard.screenshot(timeout=30)

    assert raised.value.context.retry_after == expected_retry_after
    assert sleeps == []
    assert len(recorder.calls("/rpc/getDashScreenshot")) == 1


def test_screenshot_raises_rate_limit_error_when_the_wait_overruns_the_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "perf_counter", lambda: 3.0 if sleeps else 0.0)
    monkeypatch.setattr(time, "sleep", sleeps.append)
    recorder = RecordedTransport(
        screenshot_routes(
            "/rpc/getDashScreenshot",
            [rate_limited("1"), httpx.Response(200, json={"data": PNG_BASE64})],
        )
    )
    dashboard = make_client(recorder).get.dashboard(by_id="dash-1")

    with pytest.raises(dl.RateLimitError) as raised:
        dashboard.screenshot(timeout=2)

    assert raised.value.context.retry_after == 1.0
    assert sleeps == [1.0]
    assert len(recorder.calls("/rpc/getDashScreenshot")) == 1
