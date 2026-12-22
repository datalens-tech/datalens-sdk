from __future__ import annotations

import json
from pathlib import Path
import re
import runpy

import httpx
import pytest

import datalens_sdk as dl

SKILL = Path(dl.agent_skill_paths()[0])
REFERENCE = SKILL / "references" / "datasets.md"


def _run_example(heading: str, values: dict[str, object]) -> None:
    section = REFERENCE.read_text().split(f"\n{heading}\n", 1)[1].split("\n#", 1)[0]
    example = re.search(r"```python\n(.*?)```", section, flags=re.DOTALL)
    assert example is not None
    exec(compile(example[1], str(REFERENCE), "exec"), values)


def test_examples_trace_the_joined_instance_and_check_both_sides(capsys: pytest.CaptureFixture[str]) -> None:
    column = {"calc_mode": "direct", "source": "ShopID"}
    dataset = {
        "sources": [{"id": "sales", "title": "Sales"}, {"id": "shops", "title": "Shops"}],
        "source_avatars": [
            {"id": "a", "source_id": "sales"},
            {"id": "b", "source_id": "sales"},
            {"id": "c", "source_id": "shops"},
        ],
        "result_schema": [
            {**column, "guid": "first", "avatar_id": "a"},
            {**column, "guid": "second", "avatar_id": "b"},
        ],
        "avatar_relations": [
            {
                "id": "join",
                "join_type": "left",
                "left_avatar_id": "b",
                "right_avatar_id": "c",
                "conditions": [{"type": "binary", "operator": "eq", "left": column, "right": column}],
            }
        ],
        "rls2": {"second": [{"subject": {"subject_id": "reader"}}]},
    }

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getDataset"
        return httpx.Response(200, json={"id": "dataset", "dataset": dataset})

    with dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handle)) as client:
        ds = client.get.dataset(by_id="dataset")
        _run_example("### Trace fields to joins and sources", {"ds": ds})
        assert capsys.readouterr().out == "second Sales 1 1\n"

        verify = runpy.run_path(str(SKILL / "examples" / "dataset_fields_and_join.py"))["verify_join"]
        sales, shops = ds.sources
        assert verify(ds, facts=sales, dims=shops, join_column="ShopID").id == "join"
        with pytest.raises(SystemExit, match="Expected LEFT join"):
            verify(ds, facts=shops, dims=sales, join_column="ShopID")
        with pytest.raises(SystemExit, match="Expected LEFT join"):
            verify(ds, facts=sales, dims=shops, join_column="Other")


def test_rls_example_counts_duplicates_and_skips_repeat_publication() -> None:
    subject = {"subject_id": "reader", "subject_type": "user", "subject_name": "Reader"}
    schema = [{"guid": "shop", "title": "Shop", "calc_mode": "direct"}]
    requests: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        payload = json.loads(request.content)
        if request.url.path == "/rpc/updateDataset":
            assert payload["data"]["mode"] == "publish"
            rules = payload["data"]["dataset"]["rls2"]["shop"]
            assert [rule["allowed_value"] for rule in rules] == ["Delta", "Epsilon"]
            return httpx.Response(200, json={"id": "dataset", "dataset": payload["data"]["dataset"]})
        assert request.url.path == "/rpc/getDataset"
        published = payload.get("rev_id") == "published"
        values = ["Epsilon", "Delta"] if published else ["Delta", "Delta", "Epsilon"]
        entries = [{"subject": subject, "allowed_value": value} for value in values]
        return httpx.Response(
            200,
            json={
                "id": "dataset",
                "revId": "published" if published else "draft",
                "publishedId": "published",
                "dataset": {"result_schema": schema, "rls2": {"shop": entries}},
            },
        )

    with dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handle)) as client:
        ds = client.get.dataset(by_id="dataset")
        inputs: dict[str, object] = {"client": client, "ds": ds, "shop_guid": "shop", "user_id": "reader"}
        _run_example("#### Replace one field's rules", inputs)
        _run_example("#### Replace one field's rules", inputs)

    assert requests == ["/rpc/getDataset", "/rpc/updateDataset", "/rpc/getDataset", "/rpc/getDataset"]
