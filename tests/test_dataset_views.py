from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from typing import get_args

import pytest

import datalens_sdk as dl
from datalens_sdk.domain.dataset import SourcesProxy
from datalens_sdk.domain.dataset_rls import RLSRule


def test_saved_rules_are_an_immutable_snapshot_including_duplicates() -> None:
    assert dl.Dataset("ds").rls_rules == {}
    entry = {
        "field_guid": None,
        "subject": {"subject_id": "", "subject_type": "userid", "subject_name": "Current user"},
        "pattern_type": "userid",
    }
    raw = {"f": [entry, {"subject": {"subject_id": "reader"}, "allowed_value": "East"}, entry], "empty": []}
    ds = dl.Dataset("ds", rls2=raw)
    rules = ds.rls_rules
    current = dl.SavedRLSRule(
        field_guid="f", subject_id="", subject_type="userid", subject_name="Current user", pattern_type="userid"
    )
    assert rules == {
        "f": (current, dl.SavedRLSRule(field_guid="f", subject_id="reader", allowed_value="East"), current),
        "empty": (),
    }
    assert rules.get("other", ()) == ()
    with pytest.raises(TypeError):
        rules["f"] = ()  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        rules["f"][0].subject_id = "other"  # type: ignore[misc]
    raw["f"].clear()
    assert len(rules["f"]) == 3
    assert ds.rls_rules["f"] == ()


@pytest.mark.parametrize("kind", [None, "unknown", "notfound", "user", "userid", "group", "all"])
def test_saved_subject_is_distinct_from_write_defaults(kind: str | None) -> None:
    subject = {"subject_id": "id"}
    if kind is not None:
        subject["subject_type"] = kind
    raw = {"bucket": [{"field_guid": "explicit", "subject": subject, "allowed_value": None, "pattern_type": "all"}]}
    (rule,) = dl.Dataset("ds", rls2=raw).rls_rules["bucket"]
    assert rule.subject_type == kind
    assert rule.field_guid == "explicit"
    assert rule.allowed_value is None
    assert rule.pattern_type == "all"
    assert RLSRule("id").subject_type == "user"
    assert set(get_args(dl.RLSSubjectType)) == {"user", "group", "userid", "all"}


def test_exact_source_and_avatar_lookups_keep_legacy_matching_separate() -> None:
    first = dl.Source("one", "PG_TABLE", "two", None, "postgres")
    second = replace(first, id="two", title="orders")
    avatars = (
        {"id": "a", "source_id": "one", "title": "first", "managed_by": "user"},
        {"id": "b", "source_id": "one", "managed_by": "user"},
    )
    ds = dl.Dataset("ds", "name", "enterprise", "", None, SourcesProxy([first, second]), avatars)
    assert ds.sources.by_alias("two") is first
    assert ds.sources.by_id("two") is second
    assert ds.find_source_avatar("one") is avatars[0]
    assert ds.find_source_avatar("first") is avatars[0]
    assert ds.avatars.by_id("b") == dl.SourceAvatar(id="b", source_id="one")
    with pytest.raises(dl.DataLensValidationError, match="orders"):
        ds.sources.by_id("orders")
    for alias in ("first", "one"):
        with pytest.raises(dl.DataLensValidationError, match=alias):
            ds.avatars.by_id(alias)

    duplicate = replace(ds, sources=SourcesProxy([first, first]), source_avatars=avatars + avatars)
    with pytest.raises(dl.DataLensValidationError, match="Duplicate"):
        duplicate.sources.by_id("one")
    with pytest.raises(dl.DataLensValidationError, match="Duplicate"):
        duplicate.avatars.by_id("b")


def test_join_index_reuses_tuples_for_both_sides_and_preserves_order() -> None:
    raw = (
        {"id": "left", "left_avatar_id": "a"},
        {"id": "right", "left_avatar_id": "b", "right_avatar_id": "a", "join_type": "right"},
        {"id": "self", "left_avatar_id": "a", "right_avatar_id": "a", "required": True},
        {"id": "partial"},
        {"id": "last", "right_avatar_id": "a"},
    )
    ds = dl.Dataset("ds", avatar_relations=raw)
    assert ds.relations is ds.avatar_relations is raw
    joins = ds.joins
    assert joins[3] == dl.DatasetJoin(id="partial")
    assert joins[1].join_type == "right"
    assert joins[2].required is True
    related = joins.for_avatar("a")
    assert related == (joins[0], joins[1], joins[2], joins[4])
    assert joins.for_avatar("a") is related
    assert joins.for_avatar("b") == (joins[1],)
    assert joins.for_avatar("other") == ()
    assert replace(ds, avatar_relations=()).joins.for_avatar("a") == ()
    assert dl.JoinCondition("a", "b", "lt").operator == "lt"


@pytest.mark.parametrize("valid", [True, False, None])
def test_validity_does_not_change_field_identity(valid: bool | None) -> None:
    field = dl.DatasetField("guid", "Title", "column", "direct")
    assert field.valid is None
    reported = replace(field, raw={"valid": valid})
    assert reported.valid is valid
    assert reported == field
    assert hash(reported) == hash(field)
    avatar = {"id": "a", "is_root": False, "managed_by": "user"}
    if valid is not None:
        avatar["valid"] = valid
    root, partial = dl.Dataset("ds", source_avatars=(avatar, {"id": "b", "managed_by": None})).avatars
    assert root.valid is valid
    assert root.is_root is False
    assert partial == dl.SourceAvatar(id="b")


@pytest.mark.parametrize(
    ("parameters", "table", "query"),
    [
        ({"table_name": "orders"}, "orders", None),
        ({"subsql": "SELECT * FROM orders"}, None, "SELECT * FROM orders"),
        ({"table_names": "orders,shops"}, None, None),
        ({"directory_path": "orders", "range_from": "01", "range_to": "02"}, None, None),
        ({"table_name": ["orders"], "subsql": None}, None, None),
    ],
)
def test_single_table_and_subsql_are_explicit_only(
    parameters: dict[str, object], table: str | None, query: str | None
) -> None:
    source = dl.Source("id", "type", "title", None, "connection", parameters, (), False)
    assert source.table_name == table
    assert source.subsql == query
    assert source.parameters is parameters
    assert source.valid is False


def test_malformed_nested_details_fail_only_when_the_corresponding_view_is_requested() -> None:
    condition = {"type": "binary", "operator": "eq", "left": {"calc_mode": "unsupported"}, "right": {}}
    raw = ({"id": "j", "conditions": [condition]},)
    rules: dict[str, object] = {"f": [{"subject": {}}]}
    ds = dl.Dataset("ds", rls2=rules, avatar_relations=raw)
    assert ds.relations == raw
    assert ds.rls2 == rules
    assert not ds.avatars
    with pytest.raises(dl.DataLensValidationError, match="subject_id"):
        _ = ds.rls_rules
    with pytest.raises(dl.DataLensValidationError, match="calc_mode"):
        _ = ds.joins


@pytest.mark.parametrize("kind", [None, "future"], ids=["missing", "unknown"])
def test_join_condition_requires_binary_type(kind: str | None) -> None:
    operand = {"calc_mode": "direct", "source": "id"}
    condition: dict[str, object] = {"operator": "eq", "left": operand, "right": operand}
    if kind is not None:
        condition["type"] = kind
    ds = dl.Dataset("ds", avatar_relations=({"id": "j", "conditions": [condition]},))
    with pytest.raises(dl.DataLensValidationError, match=r"avatar_relations.*conditions.*type"):
        _ = ds.joins
    condition["type"] = "binary"
    assert ds.joins[0].conditions[0].operator == "eq"
