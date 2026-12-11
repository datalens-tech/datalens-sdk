from __future__ import annotations

import json
from pathlib import Path
import re

import httpx

import datalens_sdk as dl

REFERENCES = Path(__file__).parents[1] / "skills" / "datalens-sdk" / "references"


def test_delegation_example_checks_each_edge_in_the_correct_context() -> None:
    reference = (REFERENCES / "shared-entries.md").read_text()
    example = re.search(r"```python\n(.*?)```", reference, flags=re.DOTALL)
    assert example is not None
    assert "get_delegation" in example[1]
    requests: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rpc/getSharedEntryDelegation"
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(
            200,
            json={"sourceId": payload["sourceId"], "targetId": payload["targetId"], "isDelegated": True},
        )

    with dl.DataLensClientYC(auth=None, transport=httpx.MockTransport(handler)) as client:
        exec(
            compile(example[1], str(REFERENCES / "shared-entries.md"), "exec"),
            {
                "client": client,
                "dataset_id": "dataset-id",
                "workbook_id": "workbook-id",
                "connection_id": "connection-id",
            },
        )

    assert requests == [
        {"sourceId": "dataset-id", "targetId": "workbook-id"},
        {"sourceId": "connection-id", "targetId": "dataset-id", "bindedWorkbookId": "workbook-id"},
    ]
