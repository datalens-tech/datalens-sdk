from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import ExitStack
from functools import partial
import json
import traceback
from typing import cast

import httpx
import pytest

import datalens_sdk as dl
from datalens_sdk.http import JSONResponse

PRIVATE_VALUE = "synthetic-private-value@example.test"


def _assert_redacted(error: dl.DataLensError) -> None:
    assert PRIVATE_VALUE not in str(error)
    assert PRIVATE_VALUE not in "".join(traceback.format_exception(error))
    assert error.__cause__ is None
    assert error.__context__ is None


@pytest.mark.parametrize(
    ("rpc", "response", "error_type", "reason"),
    [
        ("modifyPermissions", {"result": PRIVATE_VALUE}, dl.InvalidResponseError, "literal_error"),
        ("modifyPermissions", [PRIVATE_VALUE], dl.InvalidResponseError, "response root is not an object"),
        ("updateWorkbookAccessBindings", {"done": PRIVATE_VALUE}, dl.DTOValidationError, "bool_type"),
        ("updateCollectionAccessBindings", {"done": PRIVATE_VALUE}, dl.DTOValidationError, "bool_type"),
    ],
)
def test_malformed_write_receipt_preserves_context_without_replay(
    rpc: str, response: object, error_type: type[dl.DataLensAPIError], reason: str
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=response, headers={"x-request-id": "write-receipt"})

    with dl.DataLensClientYC(
        auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(handler)
    ) as sdk:
        write: Callable[[], object]
        if rpc == "modifyPermissions":
            write = partial(sdk.permissions.entry_acl.modify, entry_id="entry", diff=dl.EntryPermissionsDiff())
        elif rpc == "updateWorkbookAccessBindings":
            write = partial(sdk.permissions.workbook.modify, workbook_id="workbook", deltas=())
        else:
            write = partial(sdk.permissions.collection.modify, collection_id="collection", deltas=())
        with pytest.raises(error_type, match=reason) as error:
            write()

    assert [request.url.path for request in requests] == [f"/rpc/{rpc}"]
    assert error.value.context.request_id == "write-receipt"
    assert error.value.context.request_url == f"https://datalens.test/rpc/{rpc}"
    assert error.value.context.request_method == "POST"
    assert error.value.context.attempts == 1
    assert error.value.context.status_code == 502
    assert error.value.context.response_status_code == 200
    _assert_redacted(error.value)


def test_permission_read_redacts_validation_values_and_dynamic_keys() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getPermissionsBulk"
        return httpx.Response(
            200,
            json={"entries": {PRIVATE_VALUE: {"error": PRIVATE_VALUE}}, "workbooks": {}, "collections": {}},
            headers={"x-request-id": "bulk-read"},
        )

    with (
        dl.DataLensClientYC(auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(handler)) as sdk,
        pytest.raises(dl.DTOValidationError, match="literal_error") as error,
    ):
        sdk.permissions.effective.get_bulk(entry_ids=("entry",))

    assert error.value.context.request_id == "bulk-read"
    _assert_redacted(error.value)


def test_permission_request_redacts_validation_values_before_dispatch() -> None:
    def unexpected_request(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected request to {request.url}")

    subject = dl.RoleSubject(id="fixture", type=cast(dl.RoleSubjectType, PRIVATE_VALUE))
    with (
        dl.DataLensClientYC(
            auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(unexpected_request)
        ) as sdk,
        pytest.raises(dl.DataLensValidationError, match="literal_error") as error,
    ):
        sdk.permissions.collection.modify(
            collection_id="collection",
            deltas=(dl.RoleBindingDelta(action="ADD", role_id="role", subject=subject),),
        )

    _assert_redacted(error.value)


def test_effective_entries_skips_http_for_empty_ids() -> None:
    def unexpected_request(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected request to {request.url}")

    with dl.DataLensClientYC(
        auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(unexpected_request)
    ) as sdk:
        assert sdk.permissions.effective.get_entries(entry_ids=()) == {}


@pytest.mark.parametrize("body", [b"", b"null", b"[]"], ids=["empty", "null", "array"])
def test_effective_entries_rejects_invalid_root_for_requested_entries(body: bytes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getEntriesPermissions"
        return httpx.Response(200, content=body, headers={"x-request-id": "effective-read"})

    with (
        dl.DataLensClientYC(auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(handler)) as sdk,
        pytest.raises(dl.InvalidResponseError, match="getEntriesPermissions") as error,
    ):
        sdk.permissions.effective.get_entries(entry_ids=("entry",))

    assert error.value.context.request_id == "effective-read"
    assert error.value.context.request_url == "https://datalens.test/rpc/getEntriesPermissions"
    assert error.value.context.request_method == "POST"
    assert error.value.context.attempts == 1
    assert error.value.context.status_code == 502
    assert error.value.context.response_status_code == 200


def test_effective_entries_accepts_an_empty_result_object_for_requested_entries() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getEntriesPermissions"
        return httpx.Response(200, json={})

    with dl.DataLensClientYC(
        auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(handler)
    ) as sdk:
        assert sdk.permissions.effective.get_entries(entry_ids=("entry",)) == {}


class _ObjectDispatchTrackingHTTPClient(dl.DataLensHTTPClient):
    object_calls: list[str]

    def post_json_object(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: dl.RetryPolicy = dl.DEFAULT_RETRY_POLICY,
        accept_response: dl.ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]:
        self.object_calls.append(path)
        return super().post_json_object(path, body, retry_policy=retry_policy, accept_response=accept_response)


class _InjectedEffectiveHTTPClient:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.object_calls: list[str] = []
        self.raw_calls: list[str] = []

    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: dl.RetryPolicy = dl.DEFAULT_RETRY_POLICY,
        accept_response: dl.ResponseAcceptancePredicate | None = None,
    ) -> object:
        self.raw_calls.append(path)
        return json.loads(self.body) if self.body else None

    def post_json_object(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: dl.RetryPolicy = dl.DEFAULT_RETRY_POLICY,
        accept_response: dl.ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]:
        self.object_calls.append(path)
        if path == "/rpc/getPermissions":
            return {"editable": True, "permissions": {}, "pendingPermissions": {}}
        return {}


@pytest.mark.parametrize("client_kind", ["subclass", "protocol"])
@pytest.mark.parametrize("body", [b"", b"null", b"[]", b"{}"], ids=["empty", "null", "array", "object"])
def test_effective_entries_use_injected_raw_dispatch_for_strict_response(client_kind: str, body: bytes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rpc/getPermissions":
            return httpx.Response(200, json={"editable": True, "permissions": {}, "pendingPermissions": {}})
        assert request.url.path == "/rpc/getEntriesPermissions"
        assert json.loads(request.content) == {"entryIds": ["entry"]}
        return httpx.Response(200, content=body, headers={"x-request-id": "inherited-raw-dispatch"})

    with ExitStack() as stack:
        injected: _ObjectDispatchTrackingHTTPClient | _InjectedEffectiveHTTPClient
        if client_kind == "subclass":
            subclass = _ObjectDispatchTrackingHTTPClient(
                installation="yacloud",
                sdk_version="test",
                base_url="https://datalens.test",
                transport=httpx.MockTransport(handler),
            )
            subclass.object_calls = []
            stack.enter_context(subclass)
            injected = subclass
        else:
            injected = _InjectedEffectiveHTTPClient(body)
        sdk = stack.enter_context(dl.DataLensClientYC(http_client=injected))
        if body == b"{}":
            assert sdk.permissions.effective.get_entries(entry_ids=["entry"]) == {}
        else:
            with pytest.raises(dl.InvalidResponseError, match="getEntriesPermissions") as caught:
                sdk.permissions.effective.get_entries(entry_ids=["entry"])
            if isinstance(injected, _ObjectDispatchTrackingHTTPClient):
                assert caught.value.context.request_id == "inherited-raw-dispatch"
                assert caught.value.context.response_status_code == 200
            else:
                assert caught.value.context.request_id is None
                assert caught.value.context.response_status_code is None

        assert sdk.permissions.effective.get_entries(entry_ids=[]) == {}
        assert sdk.permissions.entry_acl.get(entry_id="entry").editable
        assert injected.object_calls == ["/rpc/getPermissions"]
        if isinstance(injected, _InjectedEffectiveHTTPClient):
            assert injected.raw_calls == ["/rpc/getEntriesPermissions"]


class _RawDispatchTrackingHTTPClient(dl.DataLensHTTPClient):
    raw_calls: list[str]

    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: dl.RetryPolicy = dl.DEFAULT_RETRY_POLICY,
        accept_response: dl.ResponseAcceptancePredicate | None = None,
    ) -> object | None:
        self.raw_calls.append(path)
        if path == "/rpc/getPermissions":
            return {"editable": True, "permissions": {}, "pendingPermissions": {}}
        return None


def test_permissions_preserve_raw_override_for_strict_and_permissive_dispatch() -> None:
    def unexpected_request(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected request to {request.url}")

    injected = _RawDispatchTrackingHTTPClient(
        installation="yacloud",
        sdk_version="test",
        base_url="https://datalens.test",
        transport=httpx.MockTransport(unexpected_request),
    )
    injected.raw_calls = []
    with injected, dl.DataLensClientYC(http_client=injected) as sdk:
        with pytest.raises(dl.InvalidResponseError, match="getEntriesPermissions") as caught:
            sdk.permissions.effective.get_entries(entry_ids=["entry"])
        assert sdk.permissions.entry_acl.get(entry_id="entry").editable

    assert caught.value.context.request_id is None
    assert caught.value.context.response_status_code is None
    assert injected.raw_calls == ["/rpc/getEntriesPermissions", "/rpc/getPermissions"]


class _MetadataEffectiveHTTPClient(_InjectedEffectiveHTTPClient):
    def __init__(self) -> None:
        super().__init__(body=b"[]")
        self.metadata_calls: list[tuple[str, bool]] = []

    def post_json_with_metadata(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: dl.RetryPolicy,
        prefer_object: bool,
    ) -> JSONResponse:
        self.metadata_calls.append((path, prefer_object))
        if path == "/rpc/getPermissions":
            return JSONResponse(payload={"editable": True, "permissions": {}, "pendingPermissions": {}})
        return JSONResponse(
            payload=json.loads(self.body),
            request_url=f"https://datalens.test/api{path}",
            request_id="opt-in-metadata",
            attempts=2,
            response_status_code=200,
        )


def test_injected_permissions_transport_can_supply_response_metadata() -> None:
    injected = _MetadataEffectiveHTTPClient()

    with dl.DataLensClientYC(http_client=injected) as sdk:
        with pytest.raises(dl.InvalidResponseError, match="getEntriesPermissions") as caught:
            sdk.permissions.effective.get_entries(entry_ids=["entry"])
        assert sdk.permissions.entry_acl.get(entry_id="entry").editable

    assert caught.value.context.request_id == "opt-in-metadata"
    assert caught.value.context.request_url == "https://datalens.test/api/rpc/getEntriesPermissions"
    assert caught.value.context.response_status_code == 200
    assert caught.value.context.attempts == 2
    assert injected.metadata_calls == [("/rpc/getEntriesPermissions", False), ("/rpc/getPermissions", True)]
    assert injected.raw_calls == []
    assert injected.object_calls == []
