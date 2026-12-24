from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
import re
from typing import Literal, Protocol

from pydantic import ValidationError

from datalens_sdk.api._permission_validation import (
    build_permission_payload,
    parse_permission_response,
    permission_response_error,
)
from datalens_sdk.converter.entry import EntryMutationConverter, EntryMutationDtoModule
from datalens_sdk.converter.entry_acl import EntryAclConverter, EntryAclDtoModule, EntryAclSuggestionsConverter
from datalens_sdk.converter.entry_state import EntryStateConverter, EntryStateDtoModule, EntryStateRecord
from datalens_sdk.converter.navigation import NavigationConverter, NavigationDtoModule
from datalens_sdk.converter.revisions import EntryRevisionsConverter, EntryRevisionsDtoModule
from datalens_sdk.domain.entry_location import EntryLocation, workbook_id_from_location
from datalens_sdk.domain.navigation import (
    EntryMoveResult,
    EntryRelation,
    Page,
    Pager,
    RelationOptions,
)
from datalens_sdk.domain.permissions import (
    EntryPermissions,
    EntryPermissionsCopyResult,
    EntryPermissionsDiff,
    EntryPermissionsModificationResult,
    EntryPermissionSubject,
    copy_permissions_diff,
)
from datalens_sdk.domain.revisions import EntryRevision, EntryRevisionsOptions
from datalens_sdk.errors import (
    DataLensValidationError,
    NotSupportedError,
    RecursivePermissionsError,
    RecursivePermissionsFailurePhase,
    translate_dto_validation_error,
    translate_invalid_response_error,
)
from datalens_sdk.http import (
    DEFAULT_RETRY_POLICY,
    TRANSIENT_RETRY_POLICY,
    HTTPClientProtocol,
    JSONResponse,
    RetryPolicy,
    post_json_response,
)

# The SDK caps each request at 100 input IDs. page_size controls the number of results per request.
_RELATIONS_BATCH_SIZE = 100


def _next_recursive_acl_page(token: str, page: int | None, response: JSONResponse) -> int:
    try:
        next_page = int(token) if token.isascii() and token.isdecimal() else None
    except ValueError:
        # An interpreter digit limit can reject even a strictly decimal string.
        next_page = None
    if next_page is None:
        reason = "nextPageToken is not a supported decimal page number"
    elif next_page <= (page or 0):
        reason = "nextPageToken did not advance"
    else:
        return next_page
    raise permission_response_error("modifyPermissions", response, reason, invalid_response=True)


def validate_entry_id(entry_id: str, pattern: str | None) -> None:
    if pattern is not None and re.fullmatch(pattern, entry_id) is None:
        raise DataLensValidationError(f"Entry ID must match {pattern}")


def validate_visualization_location(location: EntryLocation, *, workbook_only: bool) -> None:
    if workbook_only and workbook_id_from_location(location) is None:
        raise NotSupportedError("Creating charts and dashboards on this installation requires a workbook location")


class EntriesAPI:
    def __init__(self, client: HTTPClientProtocol, *, folders: bool = True) -> None:
        self._client = client
        self._folders = folders

    def _response(
        self,
        path: str,
        body: dict[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    ) -> object:
        response = self._client.post_json(path, body, retry_policy=retry_policy)
        return {} if response is None else response

    def _post_object(
        self,
        path: str,
        body: dict[str, object],
        *,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    ) -> dict[str, object]:
        return self._client.post_json_object(path, body, retry_policy=retry_policy)

    def get(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post_object("/rpc/getEntries", payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def list_directory(self, payload: dict[str, object]) -> dict[str, object]:
        if not self._folders:
            raise NotSupportedError("Folders are not available on this installation")
        return self._post_object("/rpc/listDirectory", payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def get_revisions(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post_object("/rpc/getRevisions", payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def get_state(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post_object("/rpc/getEntryState", payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def create_state(self, payload: dict[str, object]) -> dict[str, object]:
        # US derives the hash from the payload and deduplicates records, so a retried create is idempotent.
        return self._post_object("/rpc/createEntryState", payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def get_relations(self, payload: dict[str, object]) -> dict[str, object]:
        return self._post_object("/rpc/getEntriesRelations", payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def get_permissions(self, payload: dict[str, object]) -> JSONResponse:
        return post_json_response(self._client, "/rpc/getPermissions", payload, retry_policy=TRANSIENT_RETRY_POLICY)

    def modify_permissions(self, payload: dict[str, object]) -> JSONResponse:
        return post_json_response(self._client, "/rpc/modifyPermissions", payload, retry_policy=DEFAULT_RETRY_POLICY)

    def suggest_permission_subjects(self, payload: dict[str, object]) -> JSONResponse:
        return post_json_response(
            self._client, "/rpc/dlsSuggest", payload, retry_policy=TRANSIENT_RETRY_POLICY, expect_object=False
        )

    def move(self, payload: dict[str, object]) -> list[Mapping[str, object]]:
        if not self._folders:
            raise NotSupportedError("Folders are not available on this installation")
        response = self._response("/rpc/moveFolderEntry", payload)
        if not isinstance(response, list) or not all(isinstance(item, Mapping) for item in response):
            raise translate_invalid_response_error(
                operation="/rpc/moveFolderEntry", reason="response root is not an array"
            )
        return response

    def rename(self, payload: dict[str, object]) -> None:
        response = self._response("/rpc/renameEntry", payload)
        if not isinstance(response, list) or not all(isinstance(item, Mapping) for item in response):
            raise translate_invalid_response_error(operation="/rpc/renameEntry", reason="response root is not an array")


class EntriesDtoModule(
    EntryMutationDtoModule,
    EntryAclDtoModule,
    NavigationDtoModule,
    EntryRevisionsDtoModule,
    EntryStateDtoModule,
    Protocol,
): ...


class EntriesService:
    def __init__(
        self,
        *,
        api: EntriesAPI,
        dto_module: EntriesDtoModule | None = None,
        id_patterns: Mapping[str, str] | None = None,
    ) -> None:
        self._id_patterns = id_patterns or {}
        self._api = api
        self._dto_module = dto_module

    def get_entry_revisions(
        self,
        entry_id: str,
        options: EntryRevisionsOptions,
    ) -> Pager[EntryRevision]:
        try:
            first_payload = EntryRevisionsConverter.to_payload(
                entry_id,
                options,
                page_token=options.page_token,
                dto_module=self._dto_module,
            )
        except ValidationError as exc:
            raise DataLensValidationError(str(exc)) from exc

        def load() -> Iterator[Page[EntryRevision]]:
            page_token = options.page_token
            seen_tokens = set() if page_token is None else {page_token}
            payload = first_payload
            while True:
                try:
                    page = EntryRevisionsConverter.to_domain(
                        self._api.get_revisions(payload),
                        dto_module=self._dto_module,
                    )
                except ValidationError as exc:
                    raise translate_dto_validation_error(operation="getRevisions", reason=str(exc)) from exc
                next_token = page.next_page_token
                yield page
                if not next_token:
                    return
                if next_token in seen_tokens:
                    raise translate_invalid_response_error(
                        operation="getRevisions",
                        reason="pagination returned a repeated nextPageToken",
                    )
                seen_tokens.add(next_token)
                payload = EntryRevisionsConverter.to_payload(
                    entry_id,
                    options,
                    page_token=next_token,
                    dto_module=self._dto_module,
                )

        return Pager(load)

    def get_entry_state(self, entry_id: str, hash: str) -> EntryStateRecord:
        validate_entry_id(entry_id, self._id_patterns.get("GetStateArgs"))
        try:
            payload = EntryStateConverter.get_payload(entry_id, hash, dto_module=self._dto_module)
        except ValidationError as exc:
            raise DataLensValidationError(str(exc)) from exc
        response = self._api.get_state(payload)
        try:
            record = EntryStateConverter.to_record(response, dto_module=self._dto_module)
            validate_entry_id(record.entry_id, self._id_patterns.get("GetStateResult"))
            return record
        except (ValidationError, DataLensValidationError) as exc:
            raise translate_dto_validation_error(operation="getEntryState", reason=str(exc)) from exc

    def create_entry_state(self, entry_id: str, data: Mapping[str, object]) -> str:
        validate_entry_id(entry_id, self._id_patterns.get("CreateStateArgs"))
        try:
            payload = EntryStateConverter.create_payload(entry_id, data, dto_module=self._dto_module)
        except ValidationError as exc:
            raise DataLensValidationError(str(exc)) from exc
        response = self._api.create_state(payload)
        try:
            return EntryStateConverter.hash_from_create(response, dto_module=self._dto_module)
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="createEntryState", reason=str(exc)) from exc

    def get_permissions(self, *, entry_id: str) -> EntryPermissions:
        payload = build_permission_payload(
            "getPermissions", lambda: EntryAclConverter.get_payload(entry_id, dto_module=self._dto_module)
        )
        return parse_permission_response(
            "getPermissions",
            self._api.get_permissions(payload),
            lambda raw: EntryAclConverter.get_result(raw, dto_module=self._dto_module),
            invalid_response=True,
        )

    def modify_permissions(
        self,
        *,
        entry_id: str,
        diff: EntryPermissionsDiff,
        nested: bool = False,
        page_size: int | None = None,
    ) -> EntryPermissionsModificationResult:
        payload = build_permission_payload(
            "modifyPermissions",
            lambda: EntryAclConverter.modify_payload(
                entry_id, diff, nested=nested, page_size=page_size, dto_module=self._dto_module
            ),
        )
        if nested:
            return self._modify_permissions_recursive(entry_id=entry_id, payload=payload)
        receipt, _, _ = self._modify_permissions_page(payload)
        return receipt

    def copy_permissions(
        self,
        *,
        source_entry_id: str,
        target_entry_id: str,
        mode: Literal["replace", "merge"],
        nested: bool = False,
    ) -> EntryPermissionsCopyResult:
        if mode not in ("replace", "merge"):
            raise DataLensValidationError("copy: mode must be 'replace' or 'merge'")
        if not isinstance(nested, bool):
            raise DataLensValidationError("copy: nested must be a boolean")
        if not isinstance(source_entry_id, str) or not isinstance(target_entry_id, str):
            raise DataLensValidationError("copy: source_entry_id and target_entry_id must be strings")
        if source_entry_id == target_entry_id:
            raise DataLensValidationError("copy: source_entry_id and target_entry_id must differ")
        source = self.get_permissions(entry_id=source_entry_id)
        target = self.get_permissions(entry_id=target_entry_id)
        diff = copy_permissions_diff(source.permissions, target.permissions, mode=mode)
        if not (diff.added or diff.removed or diff.modified):
            return EntryPermissionsCopyResult(modification=None)
        receipt = self.modify_permissions(entry_id=target_entry_id, diff=diff, nested=nested)
        return EntryPermissionsCopyResult(modification=receipt)

    def _modify_permissions_recursive(
        self, *, entry_id: str, payload: dict[str, object]
    ) -> EntryPermissionsModificationResult:
        acknowledged: list[EntryPermissionsModificationResult] = []
        page: int | None = None
        while True:
            phase: RecursivePermissionsFailurePhase = "page"
            try:
                receipt, token, response = self._modify_permissions_page(
                    payload if page is None else {**payload, "page": page}
                )
                acknowledged.append(receipt)
                if token is None:
                    return receipt
                phase = "continuation"
                page = _next_recursive_acl_page(token, page, response)
            except Exception as error:
                raise RecursivePermissionsError(
                    entry_id=entry_id,
                    page=page,
                    acknowledged=tuple(acknowledged),
                    error=error,
                    phase=phase,
                ) from error

    def _modify_permissions_page(
        self, payload: dict[str, object]
    ) -> tuple[EntryPermissionsModificationResult, str | None, JSONResponse]:
        response = self._api.modify_permissions(payload)
        receipt, token = parse_permission_response(
            "modifyPermissions",
            response,
            lambda raw: EntryAclConverter.modify_result(raw, dto_module=self._dto_module),
            invalid_response=True,
        )
        return receipt, token, response

    def suggest_permission_subjects(self, *, search_text: str) -> tuple[EntryPermissionSubject, ...]:
        payload = build_permission_payload(
            "dlsSuggest", lambda: EntryAclSuggestionsConverter.payload(search_text, dto_module=self._dto_module)
        )
        return parse_permission_response(
            "dlsSuggest",
            self._api.suggest_permission_subjects(payload),
            lambda raw: EntryAclSuggestionsConverter.result(raw, dto_module=self._dto_module),
        )

    def get_entry_relations(
        self,
        entry_id: str,
        options: RelationOptions,
    ) -> Pager[EntryRelation]:
        def load() -> Iterator[Page[EntryRelation]]:
            if options.max_depth != 1:
                return self._recursive_relation_pages(entry_id, options)
            return self._relation_pages((entry_id,), options)

        return Pager(load)

    def _recursive_relation_pages(
        self,
        entry_id: str,
        options: RelationOptions,
    ) -> Iterator[Page[EntryRelation]]:
        traversal_options = replace(options, scope=None)
        frontier = [entry_id]
        seen_ids = {entry_id}
        depth = 1
        while frontier:
            next_frontier: list[str] = []
            expand_neighbors = options.max_depth == "all" or depth < options.max_depth
            for page in self._relation_pages(frontier, traversal_options):
                items: list[EntryRelation] = []
                for relation in page.items:
                    if relation.id in seen_ids:
                        continue
                    seen_ids.add(relation.id)
                    if expand_neighbors:
                        next_frontier.append(relation.id)
                    if options.scope is None or relation.scope == options.scope:
                        items.append(relation)
                if items:
                    yield Page(items=tuple(items))
            frontier = next_frontier
            depth += 1

    def _relation_pages(
        self,
        entry_ids: Sequence[str],
        options: RelationOptions,
    ) -> Iterator[Page[EntryRelation]]:
        for start in range(0, len(entry_ids), _RELATIONS_BATCH_SIZE):
            batch = tuple(entry_ids[start : start + _RELATIONS_BATCH_SIZE])
            page_token: str | None = None
            seen_tokens: set[str] = set()
            while True:
                try:
                    payload = NavigationConverter.relations_payload(
                        batch,
                        options,
                        page_token=page_token,
                        dto_module=self._dto_module,
                    )
                    items, next_token = NavigationConverter.relations_result(
                        self._api.get_relations(payload),
                        dto_module=self._dto_module,
                    )
                except ValidationError as exc:
                    raise translate_dto_validation_error(operation="getEntriesRelations", reason=str(exc)) from exc
                yield Page(items=items, next_page_token=next_token)
                if not next_token:
                    break
                if next_token in seen_tokens:
                    raise translate_invalid_response_error(
                        operation="getEntriesRelations",
                        reason="pagination returned a repeated nextPageToken",
                    )
                seen_tokens.add(next_token)
                page_token = next_token

    def rename_entry(self, *, entry_id: str, name: str) -> None:
        try:
            dto = EntryMutationConverter.from_domain_rename(
                entry_id=entry_id,
                name=name,
                dto_module=self._dto_module,
            )
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="renameEntry", reason=str(exc)) from exc
        self._api.rename(dto.to_payload())

    def move_entry(
        self,
        *,
        entry_id: str,
        location: EntryLocation,
        name: str | None = None,
    ) -> EntryMoveResult:
        try:
            dto = EntryMutationConverter.from_domain_move(
                entry_id=entry_id,
                location=location,
                name=name,
                dto_module=self._dto_module,
            )
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="moveFolderEntry", reason=str(exc)) from exc
        raw = self._api.move(dto.to_payload())
        try:
            entries = EntryMutationConverter.to_domain_move_result(raw, dto_module=self._dto_module)
        except ValidationError as exc:
            raise translate_dto_validation_error(operation="moveFolderEntry", reason=str(exc)) from exc
        matches = [entry for entry in entries if entry.id == entry_id]
        if len(matches) != 1:
            raise translate_invalid_response_error(
                operation="moveFolderEntry",
                reason=f"expected exactly one moved entry with id {entry_id!r}",
            )
        return matches[0]
