from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import cast

from pydantic import ValidationError
import pytest

from datalens_sdk._generated import dto
from datalens_sdk.codegen import build_html_page_contract_meta

ROOT = Path(__file__).resolve().parents[2]
HTML_PAGE_ROUTES = (
    "/rpc/createHtmlPage",
    "/rpc/deleteHtmlPage",
    "/rpc/getHtmlPage",
    "/rpc/getHtmlPagePreviewUrl",
    "/rpc/updateHtmlPage",
)


def _spec(installation: str = "yacloud") -> dict[str, object]:
    return cast(dict[str, object], json.loads((ROOT / "spec" / f"{installation}.json").read_text()))


def test_html_page_contract_is_available_only_in_cloud() -> None:
    enterprise_paths = _spec("enterprise")["paths"]
    assert isinstance(enterprise_paths, dict)
    assert not set(HTML_PAGE_ROUTES).intersection(enterprise_paths)
    spec = _spec()
    contract = build_html_page_contract_meta(spec)

    assert set(contract["roots"]) == {
        "CreateHtmlPageArgs",
        "CreateHtmlPageResult",
        "DeleteHtmlPageArgs",
        "GetHtmlPageArgs",
        "GetHtmlPagePreviewUrlArgs",
        "GetHtmlPagePreviewUrlResult",
        "GetHtmlPageResult",
        "UpdateHtmlPageArgs",
        "UpdateHtmlPageResult",
    }
    paths = spec["paths"]
    assert isinstance(paths, dict)
    assert all(route in paths for route in HTML_PAGE_ROUTES)


def test_html_page_contract_rejects_partial_route_availability() -> None:
    spec = _spec()
    paths = spec["paths"]
    assert isinstance(paths, dict)
    del paths["/rpc/updateHtmlPage"]

    with pytest.raises(ValueError, match="HTML-page routes differ"):
        build_html_page_contract_meta(spec)


def test_html_page_contract_rejects_missing_routes() -> None:
    spec = _spec()
    paths = spec["paths"]
    assert isinstance(paths, dict)
    for route in HTML_PAGE_ROUTES:
        del paths[route]

    with pytest.raises(ValueError, match="HTML-page routes differ"):
        build_html_page_contract_meta(spec)


def test_html_page_contract_rejects_misbound_result_schema() -> None:
    spec = copy.deepcopy(_spec())
    paths = spec["paths"]
    assert isinstance(paths, dict)
    create_route = paths["/rpc/createHtmlPage"]
    assert isinstance(create_route, dict)
    post = create_route["post"]
    assert isinstance(post, dict)
    responses = post["responses"]
    assert isinstance(responses, dict)
    response = responses["200"]
    assert isinstance(response, dict)
    content = response["content"]
    assert isinstance(content, dict)
    media = content["application/json"]
    assert isinstance(media, dict)
    media["schema"] = {"$ref": "#/components/schemas/UpdateHtmlPageResult"}

    with pytest.raises(ValueError, match="schema references differ"):
        build_html_page_contract_meta(spec)


@pytest.mark.parametrize("with_token", [False, True])
def test_html_page_content_lock_token_remains_optional(with_token: bool) -> None:
    spec = _spec()
    components = cast(dict[str, object], spec["components"])
    schemas = cast(dict[str, object], components["schemas"])
    update = cast(dict[str, object], schemas["UpdateHtmlPageArgs"])
    branches = cast(list[dict[str, object]], update["anyOf"])
    branches.sort(key=lambda branch: "content" not in cast(list[str], branch["required"]))
    properties = cast(dict[str, object], branches[0]["properties"])
    properties.pop("lockToken", None)
    if with_token:
        properties["lockToken"] = {"type": "string"}

    contract = build_html_page_contract_meta(spec)
    normalized = cast(dict[str, object], contract["schemas"]["UpdateHtmlPageArgs"])
    normalized_branches = cast(list[dict[str, object]], normalized["anyOf"])
    assert ("lockToken" in cast(dict[str, object], normalized_branches[0]["properties"])) is with_token


@pytest.mark.parametrize("shape", ["required", "wrong_type", "nullable", "revision", "unknown_content_field"])
def test_html_page_content_lock_token_rejects_contract_drift(shape: str) -> None:
    spec = _spec()
    components = cast(dict[str, object], spec["components"])
    schemas = cast(dict[str, object], components["schemas"])
    update = cast(dict[str, object], schemas["UpdateHtmlPageArgs"])
    branches = cast(list[dict[str, object]], update["anyOf"])
    branches.sort(key=lambda branch: "content" not in cast(list[str], branch["required"]))
    content = cast(dict[str, object], branches[0]["properties"])
    content["lockToken"] = {"type": "string"}
    if shape == "required":
        cast(list[str], branches[0]["required"]).append("lockToken")
    elif shape == "wrong_type":
        content["lockToken"] = {"type": "integer"}
    elif shape == "nullable":
        content["lockToken"] = {"type": ["string", "null"]}
    elif shape == "revision":
        cast(dict[str, object], branches[1]["properties"])["lockToken"] = {"type": "string"}
    else:
        content["futureField"] = {"type": "string"}

    with pytest.raises(ValueError, match="UpdateHtmlPageArgs"):
        build_html_page_contract_meta(spec)


def test_html_page_update_limits_allowed_dataset_ids() -> None:
    payload = {"entryId": "page000000001", "content": "test"}
    dto.UpdateHtmlPageArgsAnyOf0DTO.model_validate({**payload, "allowedEntryIds": ["a"] * 5})
    with pytest.raises(ValidationError, match="allowedEntryIds"):
        dto.UpdateHtmlPageArgsAnyOf0DTO.model_validate({**payload, "allowedEntryIds": ["a"] * 6})
