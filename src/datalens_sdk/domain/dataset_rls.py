from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, TypeAlias, cast, get_args

from datalens_sdk.domain._dataset_read import DatasetSectionReader, objects, optional_string, string
from datalens_sdk.domain.dataset_types import RLSPatternType, RLSSubjectType
from datalens_sdk.domain.fields import DatasetField, FieldRef
from datalens_sdk.errors import DataLensValidationError

SavedRLSSubjectType: TypeAlias = Literal[RLSSubjectType, "unknown", "notfound"]


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedRLSRule:
    """A saved RLS entry. Missing and unresolved subject types remain distinct."""

    field_guid: str
    subject_id: str
    subject_type: SavedRLSSubjectType | None = None
    subject_name: str | None = None
    pattern_type: RLSPatternType = "value"
    allowed_value: str | None = None


def _saved_rule(guid: str, entry: Mapping[str, object]) -> SavedRLSRule:
    subject = entry.get("subject")
    if not isinstance(subject, Mapping):
        raise DataLensValidationError(f"rls2[{guid!r}].subject must be an object")
    subject_type = subject.get("subject_type")
    if subject_type is not None and subject_type not in get_args(SavedRLSSubjectType):
        raise DataLensValidationError(f"Unsupported rls2[{guid!r}] subject_type: {subject_type!r}")
    pattern = entry.get("pattern_type", "value")
    if pattern not in get_args(RLSPatternType):
        raise DataLensValidationError(f"Unsupported rls2[{guid!r}] pattern_type: {pattern!r}")
    field_guid = optional_string(entry.get("field_guid"), "rls2.field_guid")
    return SavedRLSRule(
        field_guid=guid if field_guid is None else field_guid,
        subject_id=string(subject.get("subject_id"), "rls2.subject.subject_id"),
        subject_type=cast(SavedRLSSubjectType | None, subject_type),
        subject_name=optional_string(subject.get("subject_name"), "rls2.subject.subject_name"),
        pattern_type=cast(RLSPatternType, pattern),
        allowed_value=optional_string(entry.get("allowed_value"), "rls2.allowed_value"),
    )


def saved_rls_rules(
    rls2: Mapping[str, object], reader: DatasetSectionReader | None = None
) -> Mapping[str, tuple[SavedRLSRule, ...]]:
    if reader is not None:
        return MappingProxyType(reader.rules(rls2))
    return MappingProxyType(
        {
            guid: tuple(_saved_rule(guid, entry) for entry in objects(entries, f"rls2[{guid!r}]"))
            for guid, entries in rls2.items()
        }
    )


@dataclass(frozen=True, slots=True)
class RLSFieldRef:
    value: str
    by_guid: bool = False

    @classmethod
    def from_field(cls, field: FieldRef, *, dataset_id: str | None, fields: Sequence[DatasetField]) -> RLSFieldRef:
        if isinstance(field, DatasetField):
            if field.dataset_id is not None and field.dataset_id != dataset_id:
                raise DataLensValidationError("RLS field belongs to another dataset")
            return cls(field.guid, by_guid=True)
        return cls(field, by_guid=any(candidate.guid == field for candidate in fields))


@dataclass(frozen=True, slots=True)
class RLSRule:
    subject_id: str
    allowed_value: str | None = None
    subject_type: RLSSubjectType = "user"
    subject_name: str | None = None
    pattern_type: RLSPatternType = "value"


@dataclass(frozen=True, slots=True)
class RLSAdd:
    field: RLSFieldRef
    rule: RLSRule


@dataclass(frozen=True, slots=True)
class RLSUpdate:
    field: RLSFieldRef
    rule: RLSRule


@dataclass(frozen=True, slots=True)
class RLSDelete:
    field: RLSFieldRef


@dataclass(frozen=True, slots=True)
class RLSClear:
    """Explicitly clear the dataset's complete RLS rule set."""


RLSChange: TypeAlias = RLSAdd | RLSUpdate | RLSDelete | RLSClear
