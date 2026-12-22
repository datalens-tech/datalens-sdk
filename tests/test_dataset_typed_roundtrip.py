from __future__ import annotations

from collections import Counter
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
            {"id": "shops", "parameters": {"table_name": "stores"}},
            {"id": "orders", "parameters": {"subsql": "SELECT * FROM orders"}},
        ],
        "source_avatars": [
            {"id": "a", "source_id": "shops"},
            {"id": "b", "source_id": "shops", "valid": False},
            {"id": "c", "source_id": "orders"},
        ],
        "result_schema": [
            {**shop, "guid": "first", "avatar_id": "a"},
            {**shop, "guid": "second", "avatar_id": "b"},
            {"guid": "region", "source": "Region", "avatar_id": "c", "calc_mode": "direct"},
        ],
        "avatar_relations": [
            {
                "id": "edge",
                "left_avatar_id": "c",
                "right_avatar_id": "b",
                "join_type": "left",
                "required": True,
                "conditions": [
                    {
                        "type": "binary",
                        "operator": "eq",
                        "left": {"calc_mode": "direct", "source": "Store"},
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
    assert partial.required is False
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
