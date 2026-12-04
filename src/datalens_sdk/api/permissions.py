from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Literal, TypeVar

from pydantic import ValidationError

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
from datalens_sdk.errors import (
    DataLensAPIError,
    DataLensValidationError,
    translate_dto_validation_error,
    translate_invalid_response_error,
)
from datalens_sdk.http import (
    DEFAULT_RETRY_POLICY,
    TRANSIENT_RETRY_POLICY,
    HTTPClientProtocol,
    JSONResponse,
    post_json_response,
)

_T = TypeVar("_T")
_SAFE_VALIDATION_TYPES = frozenset(
    {
        "bool_type",
        "dict_type",
        "extra_forbidden",
        "float_type",
        "int_type",
        "list_type",
        "literal_error",
        "missing",
        "model_type",
        "none_required",
        "string_type",
        "too_long",
        "too_short",
    }
)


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
            allow_missing_body=not payload["entryIds"],
        )

    def get_bulk(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/getPermissionsBulk", payload)

    def get_root_collection(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/getRootCollectionPermissions", payload)

    def list_subjects(self, payload: dict[str, object]) -> JSONResponse:
        return self._read("/rpc/batchListMembers", payload)


def _validation_reason(error: ValidationError) -> str:
    # Pydantic locations and messages can contain arbitrary map keys and input values.
    kinds = sorted({item["type"] for item in error.errors() if item["type"] in _SAFE_VALIDATION_TYPES})
    suffix = f": {', '.join(kinds)}" if kinds else ""
    return f"schema validation failed ({error.error_count()} issues{suffix})"


def _permission_payload(operation: str, build: Callable[[], dict[str, object]]) -> dict[str, object]:
    try:
        return build()
    except ValidationError as exc:
        reason = _validation_reason(exc)
    except (ValueError, TypeError) as exc:
        raise DataLensValidationError(f"{operation}: {exc}") from exc
    raise DataLensValidationError(f"{operation}: {reason}")


def _permission_response_error(
    operation: str,
    response: JSONResponse,
    reason: str,
    *,
    invalid_response: bool,
) -> DataLensAPIError:
    translate = translate_invalid_response_error if invalid_response else translate_dto_validation_error
    return translate(
        operation=operation,
        reason=reason,
        request_url=response.request_url,
        request_id=response.request_id,
        attempts=response.attempts,
        response_status_code=response.response_status_code,
    )


def _parse_permission_response(
    operation: str,
    response: JSONResponse,
    convert: Callable[[object], _T],
    *,
    invalid_response: bool = False,
) -> _T:
    try:
        return convert(response.payload)
    except ValidationError as exc:
        reason = _validation_reason(exc)
    # Raise outside the handler so the raw validation error remains out of the exception chain.
    raise _permission_response_error(operation, response, reason, invalid_response=invalid_response)


def _pages(
    operation: str,
    payload: dict[str, object],
    fetch_page: Callable[[dict[str, object]], JSONResponse],
    convert: Callable[[object], tuple[tuple[_T, ...], str]],
) -> Pager[_T]:
    def load() -> Iterator[Page[_T]]:
        body = dict(payload)
        seen_tokens: set[str] = set()
        while True:
            response = fetch_page(body)
            items, token = _parse_permission_response(operation, response, convert)
            if token and token in seen_tokens:
                raise _permission_response_error(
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
        payload = _permission_payload(
            "listWorkbookAccessBindings",
            lambda: AccessBindingsConverter.list_workbook_payload(
                workbook_id, include_inherited=include_inherited, page_size=page_size, dto_module=self._dto_module
            ),
        )
        return _pages("listWorkbookAccessBindings", payload, self._api.list_workbook, self._binding_page)

    def list_collection(
        self, *, collection_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]:
        payload = _permission_payload(
            "listCollectionAccessBindings",
            lambda: AccessBindingsConverter.list_collection_payload(
                collection_id, include_inherited=include_inherited, page_size=page_size, dto_module=self._dto_module
            ),
        )
        return _pages("listCollectionAccessBindings", payload, self._api.list_collection, self._binding_page)

    def list_shared_entry(
        self, *, entry_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]:
        payload = _permission_payload(
            "listSharedEntryAccessBindings",
            lambda: AccessBindingsConverter.list_shared_entry_payload(
                entry_id, include_inherited=include_inherited, page_size=page_size, dto_module=self._dto_module
            ),
        )
        return _pages("listSharedEntryAccessBindings", payload, self._api.list_shared_entry, self._binding_page)

    def modify_workbook(self, *, workbook_id: str, deltas: Sequence[RoleBindingDelta]) -> DataLensOperation:
        payload = _permission_payload(
            "updateWorkbookAccessBindings",
            lambda: AccessBindingsConverter.modify_workbook_payload(workbook_id, deltas, dto_module=self._dto_module),
        )
        return _parse_permission_response(
            "updateWorkbookAccessBindings",
            self._api.modify_workbook(payload),
            lambda raw: AccessBindingsConverter.modify_result(raw, dto_module=self._dto_module),
        )

    def modify_collection(self, *, collection_id: str, deltas: Sequence[RoleBindingDelta]) -> DataLensOperation:
        payload = _permission_payload(
            "updateCollectionAccessBindings",
            lambda: AccessBindingsConverter.modify_collection_payload(
                collection_id, deltas, dto_module=self._dto_module
            ),
        )
        return _parse_permission_response(
            "updateCollectionAccessBindings",
            self._api.modify_collection(payload),
            lambda raw: AccessBindingsConverter.modify_result(raw, dto_module=self._dto_module),
        )

    def get_entries(
        self, *, entry_ids: Sequence[str]
    ) -> Mapping[str, EntryEffectivePermissionResult | EffectivePermissionError]:
        payload = _permission_payload(
            "getEntriesPermissions",
            lambda: EffectivePermissionsConverter.entries_payload(entry_ids, dto_module=self._dto_module),
        )
        return _parse_permission_response(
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
        payload = _permission_payload(
            "getPermissionsBulk",
            lambda: EffectivePermissionsConverter.bulk_payload(
                entry_ids=entry_ids,
                workbook_ids=workbook_ids,
                collection_ids=collection_ids,
                dto_module=self._dto_module,
            ),
        )
        return _parse_permission_response(
            "getPermissionsBulk",
            self._api.get_bulk(payload),
            lambda raw: EffectivePermissionsConverter.bulk_result(raw, dto_module=self._dto_module),
        )

    def get_root_collection(self) -> RootCollectionPermissions:
        return _parse_permission_response(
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
        payload = _permission_payload(
            "batchListMembers",
            lambda: DirectorySubjectsConverter.list_payload(
                search=search,
                filter=filter,
                language=language,
                subject_type=subject_type,
                page_size=page_size,
                dto_module=self._dto_module,
            ),
        )
        return _pages("batchListMembers", payload, self._api.list_subjects, self._directory_page)
