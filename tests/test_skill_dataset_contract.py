from __future__ import annotations

import json
from pathlib import Path
import re
import runpy
from unittest.mock import patch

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
    relation = {
        "id": "join",
        "join_type": "left",
        "left_avatar_id": "b",
        "right_avatar_id": "c",
        "conditions": [{"type": "binary", "operator": "eq", "left": column, "right": column}],
    }
    dataset = {
        "sources": [
            {"id": "sales", "title": "Sales", "source_type": "CH_TABLE"},
            {"id": "shops", "title": "Shops", "source_type": "CH_TABLE"},
        ],
        "source_avatars": [
            {"id": "a", "source_id": "sales", "managed_by": "user"},
            {"id": "b", "source_id": "sales", "managed_by": "user"},
            {"id": "c", "source_id": "shops", "managed_by": "user"},
        ],
        "result_schema": [
            {**column, "guid": "first", "title": "First shop", "avatar_id": "a"},
            {**column, "guid": "second", "title": "Second shop", "avatar_id": "b"},
            {**column, "guid": "third", "title": "Price", "avatar_id": "b", "source": "Price"},
        ],
        "avatar_relations": [relation],
        "rls2": {"second": [{"subject": {"subject_id": "reader"}}]},
    }

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getDataset"
        return httpx.Response(200, json={"id": "dataset", "dataset": dataset})

    with dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handle)) as client:
        ds = client.get.dataset(by_id="dataset")
        with patch.object(ds.sources, "by_id", wraps=ds.sources.by_id) as lookup:
            _run_example("### Trace fields to joins and sources", {"ds": ds})
            lookup.assert_called_once_with("sales")
        assert capsys.readouterr().out == "second Sales 1 1\nthird Sales 1 0\n"

        example = runpy.run_path(str(SKILL / "examples" / "dataset_fields_and_join.py"))
        sales, shops = ds.sources
        assert example["only_avatar_id"](ds.avatars, shops) == "c"
        with pytest.raises(SystemExit, match="Expected one instance"):
            example["only_avatar_id"](ds.avatars, sales)

        verify = example["verify_join"]
        expected = {"left_avatar_id": "b", "right_avatar_id": "c"}
        assert verify(ds, facts=sales, dims=shops, join_column="ShopID", **expected).id == "join"
        with pytest.raises(SystemExit, match="Expected LEFT join"):
            verify(ds, facts=shops, dims=sales, join_column="ShopID", **expected)
        with pytest.raises(SystemExit, match="Expected LEFT join"):
            verify(ds, facts=sales, dims=shops, join_column="Other", **expected)
        relation["left_avatar_id"] = "a"
        with pytest.raises(SystemExit, match="Expected LEFT join"):
            verify(client.get.dataset(by_id="dataset"), facts=sales, dims=shops, join_column="ShopID", **expected)


@pytest.mark.parametrize("duplicate_in_publication", [False, True], ids=["different-draft", "published-duplicate"])
def test_rls_example_compares_the_publication_and_skips_repeat_writes(duplicate_in_publication: bool) -> None:
    subject = {"subject_id": "reader", "subject_type": "user", "subject_name": "Reader"}

    def snapshot(description: str, values: list[str]) -> dict[str, object]:
        return {
            "description": description,
            "result_schema": [{"guid": "shop", "title": "Shop", "calc_mode": "direct"}],
            "rls2": {"shop": [{"subject": subject, "allowed_value": value} for value in values]},
        }

    desired = ["Epsilon", "Delta"]
    duplicate = [*desired, "Delta"]
    revisions = {
        "draft": snapshot("Unpublished changes", desired if duplicate_in_publication else duplicate),
        "v1": snapshot("Published", duplicate if duplicate_in_publication else desired),
    }
    published = "v1"
    reads: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal published
        payload = json.loads(request.content)
        if request.url.path == "/rpc/updateDataset":
            assert published == "v1"
            assert payload["data"]["mode"] == "publish"
            updated = payload["data"]["dataset"]
            assert updated["description"] == "Published"
            assert [rule["allowed_value"] for rule in updated["rls2"]["shop"]] == ["Delta", "Epsilon"]
            published = "v2"
            revisions[published] = updated
            return httpx.Response(200, json={"id": "dataset", "dataset": updated})
        assert request.url.path == "/rpc/getDataset"
        current = "draft" if published == "v1" else published
        revision = payload.get("rev_id", current)
        reads.append(revision)
        return httpx.Response(
            200,
            json={"id": "dataset", "revId": revision, "publishedId": published, "dataset": revisions[revision]},
        )

    with dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handle)) as client:
        for _ in range(2):
            _run_example(
                "#### Replace one field's rules",
                {"client": client, "dataset_id": "dataset", "shop_guid": "shop", "user_id": "reader"},
            )

    if duplicate_in_publication:
        assert published == "v2"
        assert reads == ["draft", "v1", "v2", "v2"]
    else:
        assert published == "v1"
        assert reads == ["draft", "v1", "draft", "v1"]
