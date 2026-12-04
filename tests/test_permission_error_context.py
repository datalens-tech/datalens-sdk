from __future__ import annotations

from collections.abc import Callable
from functools import partial
import traceback
from typing import cast

import httpx
import pytest

import datalens_sdk as dl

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


def test_effective_entries_preserves_empty_http_object_response_behavior() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getEntriesPermissions"
        return httpx.Response(200)

    with dl.DataLensClientYC(
        auth=None, base_url="https://datalens.test", transport=httpx.MockTransport(handler)
    ) as sdk:
        assert sdk.permissions.effective.get_entries(entry_ids=()) == {}


@pytest.mark.parametrize("body", [b"", b"null"], ids=["empty", "null"])
def test_effective_entries_rejects_missing_result_for_requested_entries(body: bytes) -> None:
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
