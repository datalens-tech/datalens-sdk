from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import ExitStack
from functools import partial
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
        sdk.permissions.caller.get_bulk(entry_ids=("entry",))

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


@pytest.mark.parametrize(
    ("body", "error_type"),
    [
        (b"", dl.DTOValidationError),
        (b"null", dl.DTOValidationError),
        (b"{}", dl.DTOValidationError),
        (b"[]", dl.InvalidResponseError),
    ],
    ids=["empty", "null", "empty-object", "array"],
)
def test_effective_bulk_rejects_invalid_response_root(body: bytes, error_type: type[dl.DataLensAPIError]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getPermissionsBulk"
        return httpx.Response(200, content=body, headers={"x-request-id": "bulk-read"})

    with (
        dl.DataLensClientYC(auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(handler)) as sdk,
        pytest.raises(error_type, match="getPermissionsBulk") as error,
    ):
        sdk.permissions.caller.get_bulk(entry_ids=("entry",))

    assert error.value.context.request_id == "bulk-read"
    assert error.value.context.request_url == "https://datalens.test/rpc/getPermissionsBulk"
    assert error.value.context.request_method == "POST"
    assert error.value.context.attempts == 1
    assert error.value.context.status_code == 502
    assert error.value.context.response_status_code == 200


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
    def __init__(self) -> None:
        self.object_calls: list[str] = []

    def post_json(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: dl.RetryPolicy = dl.DEFAULT_RETRY_POLICY,
        accept_response: dl.ResponseAcceptancePredicate | None = None,
    ) -> object:
        raise AssertionError(f"Unexpected raw call to {path}")

    def post_json_object(
        self,
        path: str,
        body: Mapping[str, object],
        *,
        retry_policy: dl.RetryPolicy = dl.DEFAULT_RETRY_POLICY,
        accept_response: dl.ResponseAcceptancePredicate | None = None,
    ) -> dict[str, object]:
        self.object_calls.append(path)
        return {"entries": {}, "workbooks": {}, "collections": {}}


@pytest.mark.parametrize("client_kind", ["subclass", "protocol"])
def test_effective_bulk_uses_injected_object_dispatch(client_kind: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getPermissionsBulk"
        return httpx.Response(200, json={"entries": {}, "workbooks": {}, "collections": {}})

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
            injected = _InjectedEffectiveHTTPClient()
        sdk = stack.enter_context(dl.DataLensClientYC(http_client=injected))
        assert sdk.permissions.caller.get_bulk(entry_ids=["entry"]) == dl.BulkPermissionsResult(
            entries={}, workbooks={}, collections={}
        )
        assert injected.object_calls == ["/rpc/getPermissionsBulk"]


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


def test_permissions_preserve_injected_raw_override() -> None:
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
        with pytest.raises(dl.DTOValidationError, match="getPermissionsBulk") as caught:
            sdk.permissions.caller.get_bulk(entry_ids=["entry"])
        assert sdk.permissions.entry_acl.get(entry_id="entry").editable

    assert caught.value.context.request_id is None
    assert caught.value.context.response_status_code is None
    assert injected.raw_calls == ["/rpc/getPermissionsBulk", "/rpc/getPermissions"]


class _MetadataEffectiveHTTPClient(_InjectedEffectiveHTTPClient):
    def __init__(self) -> None:
        super().__init__()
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
            payload={"entries": {}},
            request_url=f"https://datalens.test/api{path}",
            request_id="opt-in-metadata",
            attempts=2,
            response_status_code=200,
        )


def test_injected_permissions_transport_can_supply_response_metadata() -> None:
    injected = _MetadataEffectiveHTTPClient()

    with dl.DataLensClientYC(http_client=injected) as sdk:
        with pytest.raises(dl.DTOValidationError, match="getPermissionsBulk") as caught:
            sdk.permissions.caller.get_bulk(entry_ids=["entry"])
        assert sdk.permissions.entry_acl.get(entry_id="entry").editable

    assert caught.value.context.request_id == "opt-in-metadata"
    assert caught.value.context.request_url == "https://datalens.test/api/rpc/getPermissionsBulk"
    assert caught.value.context.response_status_code == 200
    assert caught.value.context.attempts == 2
    assert injected.metadata_calls == [("/rpc/getPermissionsBulk", True), ("/rpc/getPermissions", True)]
    assert injected.object_calls == []
