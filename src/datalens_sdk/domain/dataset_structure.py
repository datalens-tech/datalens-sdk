"""Source instances and JOINs from a single saved dataset."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, TypeAlias, TypeVar, cast, get_args, overload

from datalens_sdk.domain._dataset_read import objects, optional_string, string
from datalens_sdk.domain.connection import _optional_str
from datalens_sdk.domain.dataset_types import JoinOperator, JoinType, RawSchemaColumnPayload
from datalens_sdk.domain.fields import FieldsProxy
from datalens_sdk.errors import DataLensValidationError


@dataclass(slots=True)
class Source:
    id: str
    source_type: str
    title: str
    connection_id: str | None
    connection_type: str
    parameters: Mapping[str, object] = field(default_factory=dict)
    raw_schema: tuple[RawSchemaColumnPayload, ...] = ()
    valid: bool = True

    @property
    def fields(self) -> FieldsProxy:
        return FieldsProxy(self.raw_schema)

    @property
    def table_name(self) -> str | None:
        """The explicit table name, when the source provides one."""
        return _optional_str(self.parameters.get("table_name"))

    @property
    def subsql(self) -> str | None:
        """The source subquery, when present."""
        return _optional_str(self.parameters.get("subsql"))


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceAvatar:
    """One occurrence of a source, identified by DatasetField.avatar_id."""

    id: str
    source_id: str | None = None
    title: str | None = None
    valid: bool | None = None
    is_root: bool | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DirectJoinOperand:
    source: str
    calc_mode: Literal["direct"] = field(default="direct", init=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class FormulaJoinOperand:
    formula: str
    calc_mode: Literal["formula"] = field(default="formula", init=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResultFieldJoinOperand:
    field_id: str
    calc_mode: Literal["result_field"] = field(default="result_field", init=False)


JoinOperand: TypeAlias = DirectJoinOperand | FormulaJoinOperand | ResultFieldJoinOperand


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetJoinCondition:
    left: JoinOperand
    operator: JoinOperator
    right: JoinOperand


@dataclass(frozen=True, slots=True, kw_only=True)
class DatasetJoin:
    id: str
    left_avatar_id: str | None = None
    right_avatar_id: str | None = None
    join_type: JoinType | None = None
    required: bool = False
    conditions: tuple[DatasetJoinCondition, ...] = ()


def _avatar(raw: Mapping[str, object]) -> SourceAvatar:
    valid = raw.get("valid")
    is_root = raw.get("is_root")
    return SourceAvatar(
        id=string(raw.get("id"), "source_avatar.id"),
        source_id=optional_string(raw.get("source_id"), "source_avatar.source_id"),
        title=optional_string(raw.get("title"), "source_avatar.title"),
        valid=valid if isinstance(valid, bool) else None,
        is_root=is_root if isinstance(is_root, bool) else None,
    )


def _operand(value: object) -> JoinOperand:
    if not isinstance(value, Mapping):
        raise DataLensValidationError("JOIN operand must be an object")
    mode = value.get("calc_mode")
    if mode == "direct":
        return DirectJoinOperand(source=string(value.get("source"), "direct.source"))
    if mode == "formula":
        return FormulaJoinOperand(formula=string(value.get("formula"), "formula.formula"))
    if mode == "result_field":
        return ResultFieldJoinOperand(field_id=string(value.get("field_id"), "result_field.field_id"))
    raise DataLensValidationError(f"Unsupported JOIN operand calc_mode: {mode!r}")


def _condition(raw: Mapping[str, object]) -> DatasetJoinCondition:
    if raw.get("type") != "binary":
        raise DataLensValidationError("avatar_relations.conditions.type must be 'binary'")
    operator = raw.get("operator")
    if operator not in get_args(JoinOperator):
        raise DataLensValidationError(f"Unsupported JOIN operator: {operator!r}")
    return DatasetJoinCondition(
        left=_operand(raw.get("left")),
        operator=cast(JoinOperator, operator),
        right=_operand(raw.get("right")),
    )


def _join(raw: Mapping[str, object]) -> DatasetJoin:
    join_id = string(raw.get("id"), "avatar_relation.id")
    join_type = raw.get("join_type")
    if join_type is not None and join_type not in get_args(JoinType):
        raise DataLensValidationError(f"Unsupported join_type: {join_type!r}")
    required = raw.get("required", False)
    if not isinstance(required, bool):
        raise DataLensValidationError("avatar_relation.required must be a boolean")
    conditions = objects(raw.get("conditions", ()), f"JOIN {join_id!r}.conditions")
    return DatasetJoin(
        id=join_id,
        left_avatar_id=optional_string(raw.get("left_avatar_id"), "avatar_relation.left_avatar_id"),
        right_avatar_id=optional_string(raw.get("right_avatar_id"), "avatar_relation.right_avatar_id"),
        join_type=cast(JoinType | None, join_type),
        required=required,
        conditions=tuple(_condition(item) for item in conditions),
    )


_Item = TypeVar("_Item")


def _unique_match(matches: Sequence[_Item], kind: str, item_id: str) -> _Item:
    if not matches:
        raise DataLensValidationError(f"{kind} with id {item_id!r} not found")
    if len(matches) > 1:
        raise DataLensValidationError(f"Duplicate {kind} id {item_id!r}")
    return matches[0]


class _DatasetItems(Sequence[_Item]):
    def __init__(self, items: Iterable[_Item]) -> None:
        self._items = tuple(items)

    def __iter__(self) -> Iterator[_Item]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    @overload
    def __getitem__(self, index: int) -> _Item: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[_Item, ...]: ...

    def __getitem__(self, index: int | slice) -> _Item | tuple[_Item, ...]:
        return self._items[index]


class SourcesProxy(_DatasetItems[Source]):
    def __init__(self, sources: Sequence[Source]) -> None:
        super().__init__(sources)

    def by_id(self, source_id: str) -> Source:
        """Look up one exact source ID, rejecting missing and duplicate IDs."""
        return _unique_match([source for source in self if source.id == source_id], "source", source_id)

    def by_alias(self, alias: str) -> Source:
        """Match title or ID in order. Use by_id for an exact ID lookup."""
        for source in self:
            if source.title == alias or source.id == alias:
                return source
        raise ValueError(f"Source with alias {alias!r} not found")


class AvatarsProxy(_DatasetItems[SourceAvatar]):
    def __init__(self, avatars: Iterable[Mapping[str, object] | SourceAvatar]) -> None:
        super().__init__(item if isinstance(item, SourceAvatar) else _avatar(item) for item in avatars)
        self._by_id: dict[str, list[SourceAvatar]] = {}
        for avatar in self:
            self._by_id.setdefault(avatar.id, []).append(avatar)

    def by_id(self, avatar_id: str) -> SourceAvatar:
        """Resolve exactly one instance by ID, even when a source occurs repeatedly."""
        return _unique_match(self._by_id.get(avatar_id, []), "source avatar", avatar_id)


class JoinsProxy(_DatasetItems[DatasetJoin]):
    def __init__(self, relations: Iterable[Mapping[str, object] | DatasetJoin]) -> None:
        super().__init__(item if isinstance(item, DatasetJoin) else _join(item) for item in relations)
        grouped: dict[str, list[DatasetJoin]] = {}
        for join in self:
            left, right = join.left_avatar_id, join.right_avatar_id
            if left is not None:
                grouped.setdefault(left, []).append(join)
            if right is not None and right != left:
                grouped.setdefault(right, []).append(join)
        self._by_avatar = {key: tuple(group) for key, group in grouped.items()}

    def for_avatar(self, avatar_id: str) -> tuple[DatasetJoin, ...]:
        """Return all JOINs touching this instance in response order, or an empty tuple."""
        return self._by_avatar.get(avatar_id, ())
