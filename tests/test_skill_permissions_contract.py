from __future__ import annotations

import json
from pathlib import Path
import re

import httpx
import pytest

import datalens_sdk as dl

REFERENCES = Path(__file__).parents[1] / "skills" / "datalens-sdk" / "references"


@pytest.mark.parametrize("failure", ["timeout", "repeated_token"])
def test_recursive_acl_example_stops_without_replaying_a_failed_page(failure: str) -> None:
    reference = (REFERENCES / "permissions.md").read_text()
    continuation = reference.split("### Continue a recursive write", 1)[1]
    example = re.search(r"```python\n(.*?)```", continuation, flags=re.DOTALL)
    assert example is not None
    requests: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/modifyPermissions"
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(200, json={"result": "ok", "nextPageToken": "1"})
        assert len(requests) == 2, "A failed continuation must never be resubmitted"
        if failure == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={"result": "ok", "nextPageToken": "1"})

    expected_error = dl.DataLensError if failure == "timeout" else RuntimeError
    message = "timed out" if failure == "timeout" else "did not advance after page 1"
    with (
        dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handler)) as client,
        pytest.raises(expected_error, match=message),
    ):
        exec(
            compile(example[1], str(REFERENCES / "permissions.md"), "exec"),
            {
                "client": client,
                "diff": dl.EntryPermissionsDiff(
                    added=(dl.EntryPermissionGrant(subject="fixture-principal", grant_type="acl_view"),)
                ),
                "folder_id": "folder-id",
                "verified_page_size": 5,
            },
        )

    shared = {
        "entryId": "folder-id",
        "body": {"diff": {"added": {"acl_view": [{"subject": "fixture-principal"}]}}},
        "nested": True,
        "pageSize": 5,
    }
    assert requests == [{**shared, "page": 0}, {**shared, "page": 1}]


def test_delegation_example_checks_each_edge_in_the_correct_context() -> None:
    reference = (REFERENCES / "shared-entries.md").read_text()
    example = re.search(r"```python\n(.*?)```", reference, flags=re.DOTALL)
    assert example is not None
    assert "get_delegation" in example[1]
    requests: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getSharedEntryDelegation"
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(
            200,
            json={"sourceId": payload["sourceId"], "targetId": payload["targetId"], "isDelegated": True},
        )

    with dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handler)) as client:
        exec(
            compile(example[1], str(REFERENCES / "shared-entries.md"), "exec"),
            {
                "client": client,
                "dataset_id": "dataset-id",
                "workbook_id": "workbook-id",
                "connection_id": "connection-id",
            },
        )

    assert requests == [
        {"sourceId": "dataset-id", "targetId": "workbook-id"},
        {"sourceId": "connection-id", "targetId": "dataset-id", "bindedWorkbookId": "workbook-id"},
    ]
