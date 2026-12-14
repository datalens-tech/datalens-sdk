from __future__ import annotations

from typing import Literal, TypeAlias, get_args

from datalens_sdk.errors import DataLensValidationError

# Generic, entry-level type literals shared across entry kinds
# (dashboards, charts, datasets, connections). Mirrors the spec's
# EntryBranch / EntryUpdateMode schemas. Lives apart from navigation.py
# so navigation structures (EntryRelation, RelationOptions, Pager) can
# depend on these primitives without owning them.

EntryBranch: TypeAlias = Literal["saved", "published"]
EntryUpdateMode: TypeAlias = Literal["save", "publish"]


def validate_revision_selector(*, rev_id: str | None, branch: EntryBranch | None) -> None:
    if rev_id is not None and branch is not None:
        raise DataLensValidationError("rev_id and branch are mutually exclusive; pass only one revision selector")
    if rev_id is not None and (not isinstance(rev_id, str) or not rev_id):
        raise DataLensValidationError("rev_id must be a non-empty string")
    if branch is not None and branch not in get_args(EntryBranch):
        raise DataLensValidationError(f"branch must be one of {get_args(EntryBranch)}, got {branch!r}")


def validate_entry_update_mode(value: EntryUpdateMode) -> EntryUpdateMode:
    if value not in get_args(EntryUpdateMode):
        raise DataLensValidationError(f"mode must be one of {get_args(EntryUpdateMode)}, got {value!r}")
    return value
