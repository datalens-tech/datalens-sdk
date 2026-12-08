from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from datalens_sdk.domain.navigation import Pager
    from datalens_sdk.domain.permissions import (
        BulkPermissionsResult,
        DataLensOperation,
        DirectorySubject,
        DirectorySubjectType,
        EffectivePermissionError,
        EntryEffectivePermissionResult,
        EntryPermissions,
        EntryPermissionsCopyResult,
        EntryPermissionsDiff,
        EntryPermissionsModificationResult,
        EntryPermissionSubject,
        RoleBindingDelta,
        RootCollectionPermissions,
        SubjectRoleAssignments,
    )


@runtime_checkable
class PermissionsOperations(Protocol):
    def get_permissions(self, *, entry_id: str) -> EntryPermissions: ...

    def modify_permissions(
        self,
        *,
        entry_id: str,
        diff: EntryPermissionsDiff,
        nested: bool = False,
        page: int | None = None,
        page_size: int | None = None,
    ) -> EntryPermissionsModificationResult: ...

    def copy_permissions(
        self,
        *,
        source_entry_id: str,
        target_entry_id: str,
        mode: Literal["replace", "merge"],
        nested: bool = False,
    ) -> EntryPermissionsCopyResult: ...

    def suggest_permission_subjects(self, *, search_text: str) -> tuple[EntryPermissionSubject, ...]: ...


@runtime_checkable
class AccessPermissionsOperations(Protocol):
    def list_workbook(
        self, *, workbook_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]: ...

    def list_collection(
        self, *, collection_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]: ...

    def list_shared_entry(
        self, *, entry_id: str, include_inherited: bool | None = None, page_size: int | None = None
    ) -> Pager[SubjectRoleAssignments]: ...

    def modify_workbook(self, *, workbook_id: str, deltas: Sequence[RoleBindingDelta]) -> DataLensOperation: ...

    def modify_collection(self, *, collection_id: str, deltas: Sequence[RoleBindingDelta]) -> DataLensOperation: ...

    def get_entries(
        self, *, entry_ids: Sequence[str]
    ) -> Mapping[str, EntryEffectivePermissionResult | EffectivePermissionError]: ...

    def get_bulk(
        self,
        *,
        entry_ids: Sequence[str] | None = None,
        workbook_ids: Sequence[str] | None = None,
        collection_ids: Sequence[str] | None = None,
    ) -> BulkPermissionsResult: ...

    def get_root_collection(self) -> RootCollectionPermissions: ...

    def list_subjects(
        self,
        *,
        search: str | None = None,
        filter: str | None = None,
        language: Literal["en", "ru"] | None = None,
        subject_type: DirectorySubjectType | None = None,
        page_size: int | None = None,
    ) -> Pager[DirectorySubject]: ...
