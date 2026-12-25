from __future__ import annotations

import httpx
import pytest

import datalens_sdk as dl

ClientClass = type[dl.DataLensClientYC] | type[dl.DataLensClientEnterprise]


def _dashboard(name: str) -> httpx.Response:
    return httpx.Response(200, json={"entry": {"entryId": "dash-1", "key": f"/Reports/{name}", "data": {}}})


@pytest.mark.parametrize("client_cls", [dl.DataLensClientYC, dl.DataLensClientEnterprise])
def test_dashboard_rename_retries_only_the_follow_up_read(
    client_cls: ClientClass, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
    monkeypatch.setattr("datalens_sdk.http.time.perf_counter", lambda: 0.0)
    requests: list[httpx.Request] = []
    responses = [
        _dashboard("Sales"),
        httpx.Response(200, json=[{"entryId": "dash-1"}]),
        httpx.Response(429, headers={"Retry-After": "24"}),
        httpx.Response(429, headers={"Retry-After": "9"}),
        _dashboard("Revenue"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return responses.pop(0)

    with client_cls(
        auth=None,
        base_url="https://datalens.test",
        transport=httpx.MockTransport(handler),
        transient_retry_policy=dl.RetryPolicy(
            max_attempts=3, backoff_factor=5, max_backoff=10, respect_retry_after=True, jitter="full"
        ),
    ) as client:
        dashboard = client.get.dashboard(by_id="dash-1").rename("Revenue")

    assert dashboard.name == "Revenue"
    assert sleeps == [24.0, 9.0]
    assert [request.url.path for request in requests] == [
        "/rpc/getDashboard",
        "/rpc/renameEntry",
        "/rpc/getDashboard",
        "/rpc/getDashboard",
        "/rpc/getDashboard",
    ]
    assert requests[2].content == requests[3].content == requests[4].content


def test_transient_retries_can_be_disabled_for_permission_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "12", "x-request-id": "permissions-1"})

    with (
        dl.DataLensClientYC(
            auth=None,
            transport=httpx.MockTransport(handler),
            transient_retry_policy=dl.RetryPolicy(max_attempts=1),
        ) as client,
        pytest.raises(dl.RateLimitError) as error,
    ):
        client.permissions.entry_acl.get(entry_id="dash-1")

    assert paths == ["/rpc/getPermissions"]
    assert sleeps == []
    assert error.value.context.request_id == "permissions-1"
    assert error.value.context.retry_after == 12.0
    assert error.value.context.attempts == 1


def test_transient_policy_never_replays_permission_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("datalens_sdk.http.time.sleep", sleeps.append)
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "2"})

    with (
        dl.DataLensClientYC(
            auth=None,
            transport=httpx.MockTransport(handler),
            transient_retry_policy=dl.RetryPolicy(max_attempts=5),
        ) as client,
        pytest.raises(dl.RateLimitError) as error,
    ):
        client.permissions.entry_acl.modify(entry_id="dash-1", diff=dl.EntryPermissionsDiff())

    assert paths == ["/rpc/modifyPermissions"]
    assert sleeps == []
    assert error.value.context.attempts == 1


def test_transient_policy_does_not_repeat_a_failed_render() -> None:
    paths: list[str] = []
    responses = [_dashboard("Sales"), httpx.Response(503)]

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return responses.pop(0)

    with dl.DataLensClientYC(
        auth=None,
        transport=httpx.MockTransport(handler),
        transient_retry_policy=dl.RetryPolicy(max_attempts=4, backoff_factor=0),
    ) as client:
        dashboard = client.get.dashboard(by_id="dash-1")
        with pytest.raises(dl.ServerError):
            dashboard.screenshot()

    assert paths == ["/rpc/getDashboard", "/rpc/getDashScreenshot"]


def test_injected_http_client_owns_its_retry_policy() -> None:
    with (
        dl.DataLensHTTPClient(
            installation="yacloud",
            sdk_version="test",
            base_url="https://datalens.test",
            transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        ) as http_client,
        pytest.raises(dl.DataLensConfigurationError, match="http_client"),
    ):
        dl.DataLensClientYC(http_client=http_client, transient_retry_policy=dl.RetryPolicy(max_attempts=2))
