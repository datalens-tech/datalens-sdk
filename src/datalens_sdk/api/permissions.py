from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from functools import partial
from typing import Literal, TypeVar

from datalens_sdk.api._permission_validation import (
    build_permission_payload,
    parse_permission_response,
    permission_response_error,
)
from datalens_sdk.converter.permissions import (
    AccessBindingsConverter,
    DirectorySubjectsConverter,
    EffectivePermissionsConverter,
    PermissionsDtoModule,
)
from datalens_sdk.domain.navigation import Page, Pager
from datalens_sdk.domain.permissions import (
    BulkPermissionsResult,
    DataLensOperation,
    DirectorySubject,
    DirectorySubjectType,
    EffectivePermissionError,
    EntryEffectivePermissionResult,
    RoleBindingDelta,
    RootCollectionPermissions,
    SubjectRoleAssignments,
)
from datalens_sdk.http import (
    DEFAULT_RETRY_POLICY,
    TRANSIENT_RETRY_POLICY,
    HTTPClientProtocol,
    JSONResponse,
    post_json_response,
)

_T = TypeVar("_T")


class PermissionsAPI:
    def __init__(self, client: HTTPClientProtocol) -> None:
        self._client = client

    def _read(self, path: str, payload: dict[str, object]) -> JSONResponse:
        return post_json_response(self._client, path, payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def _write(self, path: str, payload: dict[str, object]) -> JSONResponse:
        return post_json_response(self._client, path, payload, retry_policy=DEFAULT_RETRY_POLICY)

    def list_workbook(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/listWorkbookAccessBindings", payload)

    def list_collection(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/listCollectionAccessBindings", payload)

    def list_shared_entry(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/listSharedEntryAccessBindings", payload)

    def modify_workbook(self, payload: dict[str, object]) -> JSONResponse:
        return self._write("/rpc/updateWorkbookAccessBindings", payload)

    def modify_collection(self, payload: dict[str, object]) -> JSONResponse:
        return self._write("/rpc/updateCollectionAccessBindings", payload)

    def get_entries(self, payload: dict[str, object]) -> JSONResponse:
        return post_json_response(
            self._client,
            "/rpc/getEntriesPermissions",
            payload,
            retry_policy=TRANSIENT_RETRY_POLICY,
            allow_missing_body=False,
        )

    def get_bulk(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/getPermissionsBulk", payload)

    def get_root_collection(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/getRootCollectionPermissions", payload)

    def list_subjects(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/batchListMembers", payload)


def _pages(
    operation: str,
    build_payload: Callable[[], dict[str, object]],
    fetch_page: Callable[[dict[str, object]], JSONResponse],
    convert: Callable[[object], tuple[tuple[_T, ...], str]],
) -> Pager[_T]:
    payload = build_permission_payload(operation, build_payload)

    def load() -> Iterator[Page[_T]]:
        body = dict(payload)
        seen_tokens: set[str] = set()
        while True:
            response = fetch_page(body)
            items, token = parse_permission_response(operation, response, convert)
            if token and token in seen_tokens:
                raise permission_response_error(
                    operation, response, "pagination returned a repeated nextPageToken", invalid_response=True
                )
            yield Page(items=items, next_page_token=token)
            if not token:
                return
            seen_tokens.add(token)
            body = {**payload, "pageToken": token}

    return Pager(load)


class PermissionsService:
    def __init__(self, *, api: PermissionsAPI, dto_module: PermissionsDtoModule | None = None) -> None:
        self._api = api
        self._dto_module = dto_module

    def _binding_page(self, raw: object) -> tuple[tuple[SubjectRoleAssignments, ...], str]:
        page = AccessBindingsConverter.list_result(raw, dto_module=self._dto_module)
        return page.subjects, page.next_page_token

    def list_workbook(
        self, *, workbook_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]:
        return _pages(
            "listWorkbookAccessBindings",
            partial(
                AccessBindingsConverter.list_workbook_payload,
                workbook_id,
                include_inherited=include_inherited,
                page_size=page_size,
                dto_module=self._dto_module,
            ),
            self._api.list_workbook,
            self._binding_page,
        )

    def list_collection(
        self, *, collection_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]:
        return _pages(
            "listCollectionAccessBindings",
            partial(
                AccessBindingsConverter.list_collection_payload,
                collection_id,
                include_inherited=include_inherited,
                page_size=page_size,
                dto_module=self._dto_module,
            ),
            self._api.list_collection,
            self._binding_page,
        )

    def list_shared_entry(
        self, *, entry_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]:
        return _pages(
            "listSharedEntryAccessBindings",
            partial(
                AccessBindingsConverter.list_shared_entry_payload,
                entry_id,
                include_inherited=include_inherited,
                page_size=page_size,
                dto_module=self._dto_module,
            ),
            self._api.list_shared_entry,
            self._binding_page,
        )

    def modify_workbook(self, *, workbook_id: str, deltas: Sequence[RoleBindingDelta]) -> DataLensOperation:
        payload = build_permission_payload(
            "updateWorkbookAccessBindings",
            lambda: AccessBindingsConverter.modify_workbook_payload(workbook_id, deltas, dto_module=self._dto_module),
        )
        return parse_permission_response(
            "updateWorkbookAccessBindings",
            self._api.modify_workbook(payload),
            lambda raw: AccessBindingsConverter.modify_result(raw, dto_module=self._dto_module),
        )

    def modify_collection(self, *, collection_id: str, deltas: Sequence[RoleBindingDelta]) -> DataLensOperation:
        payload = build_permission_payload(
            "updateCollectionAccessBindings",
            lambda: AccessBindingsConverter.modify_collection_payload(
                collection_id, deltas, dto_module=self._dto_module
            ),
        )
        return parse_permission_response(
            "updateCollectionAccessBindings",
            self._api.modify_collection(payload),
            lambda raw: AccessBindingsConverter.modify_result(raw, dto_module=self._dto_module),
        )

    def get_entries(
        self, *, entry_ids: Sequence[str]
    ) -> Mapping[str, EntryEffectivePermissionResult | EffectivePermissionError]:
        payload = build_permission_payload(
            "getEntriesPermissions",
            lambda: EffectivePermissionsConverter.entries_payload(entry_ids, dto_module=self._dto_module),
        )
        if not payload["entryIds"]:
            return {}
        return parse_permission_response(
            "getEntriesPermissions",
            self._api.get_entries(payload),
            lambda raw: EffectivePermissionsConverter.entries_result(raw, dto_module=self._dto_module),
        )

    def get_bulk(
        self,
        *,
        entry_ids: Sequence[str] | None = None,
        workbook_ids: Sequence[str] | None = None,
        collection_ids: Sequence[str] | None = None,
    ) -> BulkPermissionsResult:
        payload = build_permission_payload(
            "getPermissionsBulk",
            lambda: EffectivePermissionsConverter.bulk_payload(
                entry_ids=entry_ids,
                workbook_ids=workbook_ids,
                collection_ids=collection_ids,
                dto_module=self._dto_module,
            ),
        )
        return parse_permission_response(
            "getPermissionsBulk",
            self._api.get_bulk(payload),
            lambda raw: EffectivePermissionsConverter.bulk_result(raw, dto_module=self._dto_module),
        )

    def get_root_collection(self) -> RootCollectionPermissions:
        return parse_permission_response(
            "getRootCollectionPermissions",
            self._api.get_root_collection({}),
            lambda raw: EffectivePermissionsConverter.root_result(raw, dto_module=self._dto_module),
        )

    def _directory_page(self, raw: object) -> tuple[tuple[DirectorySubject, ...], str]:
        page = DirectorySubjectsConverter.list_result(raw, dto_module=self._dto_module)
        return page.subjects, page.next_page_token

    def list_subjects(
        self,
        *,
        search: str | None = None,
        filter: str | None = None,
        language: Literal["en", "ru"] | None = None,
        subject_type: DirectorySubjectType | None = None,
        page_size: int | None = None,
    ) -> Pager[DirectorySubject]:
        return _pages(
            "batchListMembers",
            partial(
                DirectorySubjectsConverter.list_payload,
                search=search,
                filter=filter,
                language=language,
                subject_type=subject_type,
                page_size=page_size,
                dto_module=self._dto_module,
            ),
            self._api.list_subjects,
            self._directory_page,
        )
