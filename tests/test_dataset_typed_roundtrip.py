from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import httpx
import pytest

import datalens_sdk as dl
from datalens_sdk._generated.dto import DatasetReadDTO
from datalens_sdk.converter.dataset import DatasetConverter


def _rule(guid: str, value: str) -> dict[str, object]:
    return {
        "field_guid": guid,
        "subject": {"subject_type": "user", "subject_id": "reader"},
        "pattern_type": "value",
        "allowed_value": value,
    }


def _content(*, updated: bool = False) -> dict[str, object]:
    shop = {"calc_mode": "direct", "source": "ShopID", "valid": True}
    return {
        "sources": [
            {"id": "shops", "title": "Shops", "source_type": "PG_TABLE", "parameters": {"table_name": "stores"}},
            {
                "id": "orders",
                "title": "Orders",
                "source_type": "PG_SUBSELECT",
                "parameters": {"subsql": "SELECT * FROM orders"},
            },
        ],
        "source_avatars": [
            {"id": "a", "source_id": "shops", "managed_by": None},
            {"id": "b", "source_id": "shops", "valid": False, "managed_by": "user", "future_avatar_field": 2},
            {"id": "c", "source_id": "orders", "managed_by": "feature"},
        ],
        "result_schema": [
            {**shop, "guid": "first", "title": "First shop", "avatar_id": "a"},
            {**shop, "guid": "second", "title": "Second shop", "avatar_id": "b"},
            {"guid": "region", "title": "Region", "source": "Region", "avatar_id": "c", "calc_mode": "direct"},
        ],
        "avatar_relations": [
            {
                "id": "edge",
                "future_relation_field": 3,
                "left_avatar_id": "c",
                "right_avatar_id": "b",
                "join_type": "left",
                "required": True,
                "conditions": [
                    {
                        "type": "binary",
                        "operator": "eq",
                        "left": {"calc_mode": "direct", "source": "Store", "future_operand_field": 4},
                        "right": {"calc_mode": "result_field", "field_id": "second"},
                    },
                    {
                        "type": "binary",
                        "operator": "ne",
                        "left": {"calc_mode": "formula", "formula": "0"},
                        "right": {"calc_mode": "direct", "source": "ShopID"},
                    },
                ],
            },
            {"id": "partial"},
        ],
        "rls2": {
            "first": [{"subject": {"subject_id": "neighbor"}, "future_rule_field": 1}],
            "second": [_rule("second", "42")] * (1 if updated else 2),
            "region": [_rule("region", "west" if updated else "east")],
        },
        "future_dataset_field": {"preserved": True},
    }


def _assert_views(dataset: dl.Dataset) -> None:
    avatars, joins, rules = dataset.avatars, dataset.joins, dataset.rls_rules
    first, second, _ = dataset.fields
    assert first.source == second.source == "ShopID"
    assert first.avatar_id == "a"
    assert joins.for_avatar(first.avatar_id) == ()
    assert second.valid is True
    assert second.avatar_id == "b"
    avatar = avatars.by_id(second.avatar_id)
    assert avatar.valid is False
    assert avatar.source_id == "shops"
    assert dataset.sources.by_id(avatar.source_id).table_name == "stores"
    assert dataset.sources.by_id("orders").subsql == "SELECT * FROM orders"

    edge, partial = joins
    assert joins.for_avatar(avatar.id) == joins.for_avatar("c") == (edge,)
    assert edge.required is True
    assert partial == dl.DatasetJoin(id="partial")
    direct, formula = edge.conditions
    assert direct.operator == "eq"
    assert direct.left.calc_mode == "direct"
    assert direct.left.source == "Store"
    assert direct.right.calc_mode == "result_field"
    assert direct.right.field_id == second.guid
    assert formula.left.calc_mode == "formula"
    assert formula.left.formula == "0"

    (neighbor,) = rules[first.guid]
    assert neighbor.field_guid == first.guid
    assert neighbor.subject_type is None
    assert neighbor.pattern_type == "value"
    assert [rule.allowed_value for rule in rules[second.guid]] == ["42", "42"]


@pytest.mark.parametrize("installation", ["yacloud", "enterprise"])
@pytest.mark.parametrize("capture_raw", [True, False], ids=["captured-raw", "model-dump"])
def test_typed_views_from_dataset_read_dto(installation: str, capture_raw: bool) -> None:
    snapshot: dict[str, object] = {"id": "dataset", "dataset": _content()}
    if not capture_raw:
        snapshot["raw"] = {}
    dto = DatasetReadDTO.model_validate(snapshot)
    dataset = DatasetConverter.to_domain(dto, installation=installation)

    _assert_views(dataset)

    assert dto.dataset == dataset.raw["dataset"] == _content()
    assert dataset.response_snapshot == {}


@pytest.mark.parametrize("as_dto", [False, True], ids=["mapping", "dto"])
@pytest.mark.parametrize("kind", [None, "future"], ids=["missing", "unknown"])
def test_section_errors_are_lazy_and_read_current_values(as_dto: bool, kind: str | None) -> None:
    operand = {"calc_mode": "direct", "source": "id"}
    condition: dict[str, object] = {"operator": "eq", "left": operand, "right": operand}
    if kind is not None:
        condition["type"] = kind
    snapshot = {
        "id": "ds",
        "dataset": {
            "source_avatars": [{"id": "a"}],
            "avatar_relations": [{"id": "j", "conditions": [condition]}],
            "rls2": {"f": [{"subject": {"subject_id": "reader"}}]},
        },
    }
    dataset = DatasetConverter.to_domain(
        DatasetReadDTO.model_validate(snapshot) if as_dto else snapshot, installation="enterprise"
    )
    assert dataset.rls_rules["f"] == (dl.SavedRLSRule(field_guid="f", subject_id="reader"),)
    with pytest.raises(dl.DataLensValidationError, match=r"source_avatars.*managed_by"):
        _ = dataset.avatars
    with pytest.raises(dl.DataLensValidationError, match=r"avatar_relations.*conditions.*type"):
        _ = dataset.joins
    assert dataset.raw == snapshot

    current = deepcopy(dataset)
    current.rls2 = {"f": [{"subject": {}, "allowed_value": "sensitive"}]}
    current.source_avatars = ({"id": "b", "managed_by": None},)
    current.avatar_relations = ({"id": "other"},)
    assert current.avatars.by_id("b") == dl.SourceAvatar(id="b")
    assert current.joins[0] == dl.DatasetJoin(id="other")
    with pytest.raises(dl.DataLensValidationError, match=r"rls2.*subject_id") as exc:
        _ = current.rls_rules
    assert "sensitive" not in str(exc.value)
    assert exc.value.__context__ is None
    assert current.raw == snapshot


@pytest.mark.parametrize("as_dto", [False, True], ids=["mapping", "dto"])
@pytest.mark.parametrize("invalid", [None, [], "sensitive", [_rule("region", "sensitive")]])
def test_invalid_rls_container_is_not_an_empty_policy(as_dto: bool, invalid: object) -> None:
    snapshot = {"dataset": {"rls2": invalid, "avatar_relations": [{"id": "j"}]}}
    dataset = DatasetConverter.to_domain(
        DatasetReadDTO.model_validate(snapshot) if as_dto else snapshot, installation="enterprise"
    )
    assert dataset.rls2 == {}
    assert dataset.joins[0].id == "j"
    for current in (dataset, deepcopy(dataset), replace(dataset)):
        with pytest.raises(dl.DataLensValidationError, match="rls2") as exc:
            _ = current.rls_rules
        assert "sensitive" not in str(exc.value)
    # Adding a local rule cannot recover the missing policy. Only a replacement can.
    assert isinstance(dataset.rls2, dict)
    dataset.rls2["shop"] = [_rule("shop", "local")]
    with pytest.raises(dl.DataLensValidationError, match="rls2"):
        _ = dataset.rls_rules
    dataset.rls2 = {}
    assert dataset.rls_rules == {}
    assert dataset.raw == snapshot


@pytest.mark.parametrize("as_dto", [False, True], ids=["mapping", "dto"])
@pytest.mark.parametrize("section", ["source_avatars", "avatar_relations"])
@pytest.mark.parametrize(
    ("invalid", "retained_ids", "suffix"),
    [
        (None, (), ""),
        ({}, (), ""),
        ([None], (), ".0"),
        ([{"id": "a", "managed_by": None}, "sensitive", {"id": "b", "managed_by": None}], ("a", "b"), ".1"),
    ],
)
def test_invalid_structure_fails_only_on_access_to_its_view(
    as_dto: bool, section: str, invalid: object, retained_ids: tuple[str, ...], suffix: str
) -> None:
    snapshot = {"dataset": {section: invalid}}
    dataset = DatasetConverter.to_domain(
        DatasetReadDTO.model_validate(snapshot) if as_dto else snapshot, installation="enterprise"
    )
    assert dataset.rls_rules == {}
    legacy = dataset.source_avatars if section == "source_avatars" else dataset.relations
    assert tuple(item["id"] for item in legacy) == retained_ids
    for current in (dataset, deepcopy(dataset), replace(dataset)):
        with pytest.raises(dl.DataLensValidationError) as exc:
            _ = current.avatars if section == "source_avatars" else current.joins
        assert f"{section}{suffix}" in str(exc.value)
        assert "sensitive" not in str(exc.value)
    repaired = replace(dataset, source_avatars=(), avatar_relations=())
    assert not repaired.avatars
    assert not repaired.joins
    assert dataset.raw == snapshot


@pytest.mark.parametrize("content", [{}, {"rls2": {}, "source_avatars": [], "avatar_relations": []}])
def test_missing_and_empty_sections_remain_readable(content: dict[str, object]) -> None:
    dataset = DatasetConverter.to_domain({"dataset": content}, installation="enterprise")
    assert not dataset.avatars
    assert not dataset.joins
    assert not dataset.rls_rules


def test_direct_and_converted_datasets_project_the_same_current_sections() -> None:
    content = _content()
    converted = DatasetConverter.to_domain({"dataset": content}, installation="enterprise")
    direct = dl.Dataset(
        "dataset",
        rls2=converted.rls2,
        source_avatars=converted.source_avatars,
        avatar_relations=converted.avatar_relations,
    )
    assert direct.rls_rules == converted.rls_rules
    assert tuple(direct.avatars) == tuple(converted.avatars)
    assert tuple(direct.joins) == tuple(converted.joins)

    for dataset in (direct, converted):
        dataset.rls2 = {"other": [{"subject": {"subject_id": ""}, "field_guid": None}]}
        dataset.source_avatars = ({"id": "other", "managed_by": None},)
        dataset.avatar_relations = ({"id": "new-join"},)
        assert dataset.rls_rules == {"other": (dl.SavedRLSRule(field_guid="other", subject_id=""),)}
        assert tuple(dataset.avatars) == (dl.SourceAvatar(id="other"),)
        assert tuple(dataset.joins) == (dl.DatasetJoin(id="new-join"),)
    assert converted.raw["dataset"] == content


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize(
    ("operand", "field"),
    [
        ({"calc_mode": "direct"}, "source"),
        ({"calc_mode": "formula"}, "formula"),
        ({"calc_mode": "result_field"}, "field_id"),
        ({"calc_mode": "formula", "formula": ["sensitive"]}, "formula"),
        ({"calc_mode": "sensitive"}, "calc_mode"),
        ({}, "calc_mode"),
    ],
)
def test_join_validation_reports_the_failing_operand_field(side: str, operand: dict[str, object], field: str) -> None:
    valid = {"calc_mode": "direct", "source": "id"}
    condition = {"type": "binary", "operator": "eq", "left": valid, "right": valid}
    invalid = {**condition, side: operand}
    relations = [{"id": "ok"}, {"id": "broken", "conditions": [condition, invalid]}]
    dataset = DatasetConverter.to_domain({"dataset": {"avatar_relations": relations}}, installation="enterprise")

    with pytest.raises(dl.DataLensValidationError) as exc:
        _ = dataset.joins

    message = str(exc.value)
    assert f"avatar_relations.1.conditions.1.{side}.{field}:" in message
    assert "sensitive" not in message
    assert "should be 'direct'" not in message
    assert exc.value.__context__ is None


@pytest.mark.parametrize(
    ("left", "diagnostic"),
    [({"calc_mode": "formula"}, "left.formula: Field required"), (None, "left: expected a JOIN operand object")],
)
def test_join_validation_keeps_errors_on_opposite_sides_separate(left: object, diagnostic: str) -> None:
    condition = {"type": "binary", "operator": "eq", "left": left, "right": {"calc_mode": "result_field"}}
    content = {"avatar_relations": [{"id": "j", "conditions": [condition]}]}
    dataset = DatasetConverter.to_domain({"dataset": content}, installation="enterprise")

    with pytest.raises(dl.DataLensValidationError) as exc:
        _ = dataset.joins
    assert f"avatar_relations.0.conditions.0.{diagnostic}" in str(exc.value)


def _publish(dataset: dl.Dataset, *, compare: bool) -> bool:
    # The caller decides which policies differ. Multiplicity matters, even when the values are identical.
    update = dataset.update
    saved = dataset.rls_rules if compare else None
    for guid, value in (("second", "42"), ("region", "west")):
        if saved is not None:
            current = Counter(
                (r.subject_type, r.subject_id, r.pattern_type, r.allowed_value) for r in saved.get(guid, ())
            )
            if current == Counter([("user", "reader", "value", value)]):
                continue
        update.delete_rls(field=guid).add_rls(field=guid, subject_id="reader", allowed_value=value)
    if not update.rls2_changes:
        return False
    update.mode("publish").execute()
    return True


@pytest.mark.parametrize("client_type", [dl.DataLensClientYC, dl.DataLensClientEnterprise])
def test_unreadable_policy_stops_sync_before_publish(
    client_type: type[dl.DataLensClientYC] | type[dl.DataLensClientEnterprise], tmp_path: Path
) -> None:
    snapshot = {"id": "dataset", "name": "Shops", "dataset": {**_content(), "rls2": [_rule("first", "sensitive")]}}
    paths: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json=snapshot)

    with client_type(auth=None, base_url="http://test", transport=httpx.MockTransport(handle)) as client:
        dataset = client.get.dataset(by_id="dataset")
        with pytest.raises(dl.DataLensValidationError, match="rls2"):
            _publish(dataset, compare=True)
        assert paths == ["/rpc/getDataset"]
        assert json.loads((dataset.to_file(tmp_path) / "dataset.json").read_text(encoding="utf-8")) == snapshot


@pytest.mark.parametrize("client_type", [dl.DataLensClientYC, dl.DataLensClientEnterprise])
@pytest.mark.parametrize("read_views", [False, True], ids=["baseline", "typed"])
def test_dataset_read_preserves_export_and_two_field_update(
    client_type: type[dl.DataLensClientYC] | type[dl.DataLensClientEnterprise], read_views: bool, tmp_path: Path
) -> None:
    snapshot = {"id": "dataset", "name": "Shops", "revId": "v1", "publishedId": "v1", "dataset": _content()}
    published = snapshot
    paths: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal published
        paths.append(request.url.path)
        body = json.loads(request.content)
        if request.url.path == "/rpc/getDataset":
            assert body == {"datasetId": "dataset"}
        else:
            assert request.url.path == "/rpc/updateDataset"
            assert body == {"datasetId": "dataset", "data": {"mode": "publish", "dataset": _content(updated=True)}}
            published = {**snapshot, "revId": "v2", "publishedId": "v2", "dataset": body["data"]["dataset"]}
        return httpx.Response(200, json=published)

    with client_type(auth=None, base_url="http://test", transport=httpx.MockTransport(handle)) as client:
        dataset = client.get.dataset(by_id="dataset")
        if read_views:
            _assert_views(dataset)
        assert dataset.raw == dataset.response_snapshot == snapshot
        assert json.loads((dataset.to_file(tmp_path) / "dataset.json").read_text(encoding="utf-8")) == snapshot
        assert paths == ["/rpc/getDataset"]

        assert _publish(dataset, compare=read_views)
        assert dataset.raw == dataset.response_snapshot == snapshot
        assert paths == ["/rpc/getDataset", "/rpc/updateDataset"]

        fresh = client.get.dataset(by_id="dataset", branch="published")
        assert fresh.rev_id == "v2"
        assert not _publish(fresh, compare=True)
        assert paths == ["/rpc/getDataset", "/rpc/updateDataset", "/rpc/getDataset"]
