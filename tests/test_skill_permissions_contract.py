from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
import json
from pathlib import Path
import re
from typing import TypeAlias

import httpx
import pytest

import datalens_sdk as dl

SKILL_ROOT = Path(dl.agent_skill_paths()[0])
REFERENCE = SKILL_ROOT / "references" / "permissions.md"
Exchange: TypeAlias = tuple[str, Mapping[str, object], httpx.Response]

VIEW_DIFF = {"added": {"acl_view": [{"subject": "verified-acl-subject"}]}}
FOLDER_CHANGE = {
    "entryId": "folder-id",
    "body": {"diff": VIEW_DIFF},
    "nested": True,
}


@contextmanager
def _client(*exchanges: Exchange, **inputs: object) -> Iterator[dict[str, object]]:
    remaining = deque(exchanges)

    def handle(request: httpx.Request) -> httpx.Response:
        assert remaining, f"Unexpected request to {request.url.path}"
        operation, payload, response = remaining.popleft()
        assert request.url.path == f"/rpc/{operation}"
        assert json.loads(request.content) == payload
        return response

    with dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handle)) as client:
        yield {"client": client, **inputs}
    assert not remaining


def _run_example(heading: str, values: dict[str, object], *, index: int = 0) -> None:
    source = REFERENCE.read_text()
    pattern = r"^(?:(?P<heading>#{1,6} [^\n]+)|```(?P<language>[^\n]*)\n(?P<body>.*?)^```)$"
    current_heading = None
    for token in re.finditer(pattern, source, flags=re.DOTALL | re.MULTILINE):
        if token["heading"] is not None:
            current_heading = token["heading"]
        elif current_heading == heading and token["language"] == "python":
            if index == 0:
                leading_lines = "\n" * source.count("\n", 0, token.start("body"))
                exec(compile(leading_lines + token["body"], str(REFERENCE), "exec"), values)
                return
            index -= 1
    pytest.fail(f"No matching Python example under {heading}")


def _write_receipt(**fields: object) -> httpx.Response:
    return httpx.Response(200, json={"result": "ok", **fields})


def _acl(granted: str | None = None, pending: str | None = None) -> httpx.Response:
    grants = {} if granted is None else {"acl_view": [{"name": granted, "kind": "user", "subject": {}}]}
    pending_grants: dict[str, object] = (
        {}
        if pending is None
        else {
            "acl_view": [
                {
                    "name": pending,
                    "kind": "user",
                    "subject": {},
                    "approver": None,
                    "description": "",
                    "extras": None,
                    "requester": None,
                }
            ]
        }
    )
    return httpx.Response(200, json={"editable": True, "permissions": grants, "pendingPermissions": pending_grants})


def test_permissions_workflow_routes_to_reference_and_continuation_contract() -> None:
    skill = (SKILL_ROOT / "SKILL.md").read_text()
    _, workflow = skill.split("### Permissions\n", 1)
    workflow = workflow.split("\n## ", 1)[0]
    assert "[permissions reference](references/permissions.md)" in workflow
    assert "[continuation contract](references/permissions.md#continue-a-recursive-write)" in workflow
    assert "### Continue a recursive write" in REFERENCE.read_text()


@pytest.mark.parametrize("lookup", ["unauthorized", "denied", "no_match", "match"])
def test_acl_diagnosis_preserves_original_error_and_scopes_navigation(lookup: str) -> None:
    exchanges: list[Exchange] = [
        (
            "getPermissions",
            {"entryId": "entry-id"},
            httpx.Response(
                404,
                json={"code": "NOT_FOUND", "message": "Missing ACL"},
                headers={"x-request-id": "acl-request"},
            ),
        ),
    ]
    if lookup != "unauthorized":
        entry = {
            "entryId": "entry-id" if lookup == "match" else "other-id",
            "scope": "widget",
            "type": "chart_node",
            "name": "Chart",
            "key": "folder/Chart",
            "workbookId": "workbook-id",
        }
        response = (
            httpx.Response(403, json={"message": "Denied"}, headers={"x-request-id": "navigation-request"})
            if lookup == "denied"
            else httpx.Response(200, json={"entries": [entry]})
        )
        exchanges.append(("getEntries", {"ids": ["entry-id"], "pageSize": 100}, response))

    with (
        _client(*exchanges, entry_id="entry-id", metadata_lookup_authorized=lookup != "unauthorized") as values,
        pytest.raises(dl.NotFoundError) as original,
    ):
        _run_example("### Diagnose an ACL 404 without replacing the original error", values)

    assert original.value.context.status_code == 404
    assert original.value.context.request_id == "acl-request"
    assert original.value.context.message == "Missing ACL"
    metadata = values["entry_metadata"]
    lookup_error = values["metadata_lookup_error"]
    if lookup == "match":
        assert isinstance(metadata, dl.EntrySummary)
        assert metadata.workbook_id == "workbook-id"
        assert lookup_error is None
    else:
        assert metadata is None
        if lookup == "denied":
            assert isinstance(lookup_error, dl.ForbiddenError)
            assert lookup_error.context.request_id == "navigation-request"
        elif lookup == "no_match":
            assert isinstance(lookup_error, LookupError)
        else:
            assert lookup_error is None


def test_acl_read_keeps_granted_and_pending_participants_separate() -> None:
    with _client(
        ("getPermissions", {"entryId": "entry-id"}, _acl("granted-id", "pending-id")),
        entry_id="entry-id",
    ) as values:
        _run_example("## Read and change an entry ACL", values)

    acl = values["acl"]
    assert isinstance(acl, dl.EntryPermissions)
    assert values["can_edit"] is True
    assert values["granted"] == acl.permissions.acl_view
    assert values["pending"] == acl.pending_permissions.acl_view
    assert [participant.name for participant in acl.permissions.acl_view] == ["granted-id"]
    assert [participant.name for participant in acl.pending_permissions.acl_view] == ["pending-id"]


def test_acl_grant_uses_verified_id_and_dispatches_one_write() -> None:
    payload = {"entryId": "entry-id", "body": {"diff": VIEW_DIFF}, "nested": False}
    with _client(
        ("modifyPermissions", payload, _write_receipt()),
        entry_id="entry-id",
        verified_acl_subject="verified-acl-subject",
    ) as values:
        _run_example("## Read and change an entry ACL", values, index=1)

    assert values["receipt"] == dl.EntryPermissionsModificationResult(result="ok")


def _view_change() -> dl.EntryPermissionsDiff:
    return dl.EntryPermissionsDiff(
        added=(dl.EntryPermissionGrant(subject="verified-acl-subject", grant_type="acl_view"),)
    )


def test_verified_recursive_example_follows_decimal_continuation() -> None:
    with _client(
        ("modifyPermissions", FOLDER_CHANGE, _write_receipt(nextPageToken="2")),
        ("modifyPermissions", FOLDER_CHANGE | {"page": 2}, _write_receipt()),
        folder_id="folder-id",
        change=_view_change(),
    ) as values:
        _run_example("### Continue a recursive write", values)

    assert values["receipt"] == dl.EntryPermissionsModificationResult(result="ok")


def test_recursive_example_stops_on_empty_token_with_receipt() -> None:
    with (
        _client(
            ("modifyPermissions", FOLDER_CHANGE, _write_receipt(nextPageToken="")),
            folder_id="folder-id",
            change=_view_change(),
        ) as values,
        pytest.raises(dl.RecursivePermissionsError) as stopped,
    ):
        _run_example("### Continue a recursive write", values)

    assert stopped.value.phase == "continuation"
    assert stopped.value.acknowledged == (dl.EntryPermissionsModificationResult(result="ok", next_page_token=""),)


def test_custom_size_recursive_example_preserves_the_size_on_continuation() -> None:
    payload = FOLDER_CHANGE | {"pageSize": 40}
    with _client(
        ("modifyPermissions", payload, _write_receipt(nextPageToken="1")),
        ("modifyPermissions", payload | {"page": 1}, _write_receipt()),
        folder_id="folder-id",
        change=_view_change(),
        verified_page_size=40,
    ) as values:
        _run_example("### Continue a recursive write", values, index=1)

    assert values["receipt"] == dl.EntryPermissionsModificationResult(result="ok")


def test_explicit_recursive_page_example_dispatches_one_request() -> None:
    with _client(
        ("modifyPermissions", FOLDER_CHANGE | {"page": 0}, _write_receipt(nextPageToken="1")),
        folder_id="folder-id",
        change=_view_change(),
    ) as values:
        _run_example("### Continue a recursive write", values, index=2)

    assert values["receipt"] == dl.EntryPermissionsModificationResult(result="ok", next_page_token="1")


@pytest.mark.parametrize("matching_grants", [False, True])
def test_recursive_copy_distinguishes_acknowledgement_and_no_write(matching_grants: bool) -> None:
    exchanges: list[Exchange] = [
        ("getPermissions", {"entryId": "source-id"}, _acl("verified-acl-subject")),
        ("getPermissions", {"entryId": "folder-id"}, _acl("verified-acl-subject" if matching_grants else None)),
    ]
    if not matching_grants:
        exchanges.extend(
            [
                ("modifyPermissions", FOLDER_CHANGE, _write_receipt(nextPageToken="2")),
                ("modifyPermissions", FOLDER_CHANGE | {"page": 2}, _write_receipt()),
            ]
        )
    with _client(*exchanges, source_entry_id="source-id", target_entry_id="folder-id") as values:
        _run_example("## Copy permissions between entries", values)

    result = values["result"]
    assert isinstance(result, dl.EntryPermissionsCopyResult)
    if matching_grants:
        assert result.modification is None
        assert values["copy_summary"] == "The folder diff was empty. No ACL write was sent."
    else:
        assert result.modification == dl.EntryPermissionsModificationResult(result="ok")
        assert values["copy_summary"] == "Final write receipt reported 'ok'."


def _binding_page(subject: str, token: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "nextPageToken": token,
            "subjectsWithBindings": [
                {
                    "subjectClaims": {"sub": subject, "subType": "USER_ACCOUNT", "email": ""},
                    "accessBindings": [],
                    "inheritedAccessBindings": [
                        {"roleId": "viewer", "inheritedFrom": {"id": "parent", "type": "collection"}}
                    ],
                }
            ],
        },
    )


def test_workbook_role_list_follows_opaque_token_and_includes_inherited_roles() -> None:
    first_page = {"workbookId": "workbook-id", "getInheritedBindings": True}
    with _client(
        ("listWorkbookAccessBindings", first_page, _binding_page("reader-1", "opaque-next")),
        ("listWorkbookAccessBindings", first_page | {"pageToken": "opaque-next"}, _binding_page("reader-2", "")),
        workbook_id="workbook-id",
    ) as values:
        _run_example("## List and change workbook or collection roles", values)

    assignments = values["assignments"]
    assert isinstance(assignments, tuple)
    assert [assignment.subject_claims.sub for assignment in assignments] == ["reader-1", "reader-2"]
    assert assignments[0].inherited_access_bindings == (
        dl.RoleAssignment(role_id="viewer", inherited_from=dl.BindingOrigin(id="parent", type="collection")),
    )


def test_workbook_role_write_uses_verified_delta_and_dispatches_one_write() -> None:
    payload = {
        "workbookId": "workbook-id",
        "deltas": [
            {"action": "ADD", "accessBinding": {"roleId": "viewer", "subject": {"id": "reader", "type": "userAccount"}}}
        ],
    }
    response = httpx.Response(
        200,
        json={
            "id": "operation-id",
            "description": "Grant role",
            "createdBy": "executor",
            "createdAt": {"seconds": "1720000000"},
            "modifiedAt": {"seconds": "1720000001"},
            "metadata": {},
            "done": False,
        },
    )
    with _client(
        ("updateWorkbookAccessBindings", payload, response),
        workbook_id="workbook-id",
        verified_role_id="viewer",
        verified_subject_id="reader",
        verified_subject_type="userAccount",
    ) as values:
        _run_example("## List and change workbook or collection roles", values, index=1)

    receipt = values["receipt"]
    assert isinstance(receipt, dl.DataLensOperation)
    assert receipt.id == "operation-id"
    assert receipt.done is False


def test_effective_bulk_example_reads_copy_flag_from_each_typed_projection() -> None:
    base_permissions = {
        "listAccessBindings": False,
        "updateAccessBindings": False,
        "limitedView": False,
        "view": False,
        "update": False,
        "move": False,
        "delete": False,
    }
    payload = {"entryIds": ["entry-id"], "workbookIds": ["workbook-id"], "collectionIds": ["collection-id"]}
    response = httpx.Response(
        200,
        json={
            "entries": {
                "entry-id": {
                    "fullPermissions": base_permissions
                    | {"copy": True, "createEntryBinding": False, "createLimitedEntryBinding": False}
                }
            },
            "workbooks": {
                "workbook-id": {"permissions": base_permissions | {"copy": False, "publish": False, "embed": False}}
            },
            "collections": {
                "collection-id": {
                    "permissions": base_permissions
                    | {
                        "copy": True,
                        "createSharedEntry": False,
                        "createCollection": False,
                        "createWorkbook": False,
                        "browse": True,
                    }
                }
            },
        },
    )
    with _client(
        ("getPermissionsBulk", payload, response),
        entry_id="entry-id",
        workbook_id="workbook-id",
        collection_id="collection-id",
    ) as values:
        _run_example("## Effective actions, dependencies, and write outcomes", values)

    assert values["entry_copy"] is True
    assert values["workbook_copy"] is False
    assert values["collection_copy"] is True
