from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import get_args, get_type_hints

import pytest

from datalens_sdk import codegen
from datalens_sdk.domain import DatasetJoin, DatasetJoinCondition, JoinOperand, SavedRLSRule

SPECS = Path(__file__).resolve().parents[1] / "spec"
INSTALLATIONS = ("enterprise", "yacloud")


@pytest.mark.parametrize("installation", INSTALLATIONS)
def test_dataset_read_accepts_extra_properties_without_mutation(installation: str) -> None:
    spec = json.loads((SPECS / f"{installation}.json").read_text())
    spec["components"]["schemas"]["RLSSubject"]["properties"]["future"] = {"type": "string"}
    spec["components"]["schemas"]["ConditionPartGeneric"]["properties"]["future"] = {"type": "string"}
    original = deepcopy(spec)

    codegen.build_dataset_read_contract_meta(spec, installation=installation)

    assert spec == original


@pytest.mark.parametrize("installation", INSTALLATIONS)
@pytest.mark.parametrize(
    ("path", "replacement", "diagnostic"),
    [
        ("RLS2ConfigEntry.properties.pattern_type.default", "all", "RLS2ConfigEntry.pattern_type.default"),
        ("RLSSubject.required", ["subject_id", "subject_type"], "RLSSubject.subject_type.required"),
        (
            "RLSSubject.properties.subject_type.enum",
            ["user", "group", "all", "userid", "notfound"],
            "RLSSubject.subject_type.enum",
        ),
        ("AvatarRelation.properties.required.default", True, "AvatarRelation.required.default"),
        (
            "ConditionPartGeneric.discriminator.mapping.direct",
            "#/components/schemas/formula",
            "ConditionPartGeneric.discriminator.mapping",
        ),
        ("SourceAvatarStrict.properties.source_id.type", "integer", "SourceAvatarStrict.source_id.type"),
        ("direct1.properties.valid.type", "boolean", "direct1.valid.type"),
        ("SubselectParameters.properties.subsql.type", "integer", "SubselectParameters.subsql.type"),
    ],
)
def test_dataset_read_rejects_contract_drift(
    installation: str, path: str, replacement: object, diagnostic: str
) -> None:
    spec = json.loads((SPECS / f"{installation}.json").read_text())
    target = spec["components"]["schemas"]
    *parents, key = path.split(".")
    for name in parents:
        target = target[name]
    target[key] = replacement

    with pytest.raises(ValueError, match=rf"{installation}.*getDataset.*expected .*got ") as exc:
        codegen.build_dataset_read_contract_meta(spec, installation=installation)

    assert diagnostic in str(exc.value)


@pytest.mark.parametrize("drifting", [{"enterprise"}, {"yacloud"}, set(INSTALLATIONS)])
def test_metadata_checks_each_dataset_read_against_the_sdk(tmp_path: Path, drifting: set[str]) -> None:
    installations = {}
    for name in INSTALLATIONS:
        spec = json.loads((SPECS / f"{name}.json").read_text())
        if name in drifting:
            spec["components"]["schemas"]["RLS2ConfigEntry"]["properties"]["pattern_type"]["default"] = "all"
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(spec))
        installations[name] = path

    with pytest.raises(ValueError, match=rf"{min(drifting)}.*pattern_type\.default.*expected 'value', got 'all'"):
        codegen.build_metadata(installations)


def test_dataset_read_follows_the_actual_response_graph() -> None:
    spec = json.loads((SPECS / "yacloud.json").read_text())
    response = spec["paths"]["/rpc/getDataset"]["post"]["responses"]["200"]["content"]["application/json"]
    schemas = spec["components"]["schemas"]
    schemas["OtherResult"] = deepcopy(schemas["DatasetRead"])
    schemas["OtherResult"]["properties"]["dataset"] = {"$ref": "#/components/schemas/OtherDataset"}
    schemas["OtherDataset"] = deepcopy(schemas["DatasetContentInternal"])
    schemas["OtherDataset"]["properties"]["rls2"] = {"type": "array"}
    response["schema"] = {"$ref": "#/components/schemas/OtherResult"}

    with pytest.raises(ValueError, match=r"OtherResult.*OtherDataset\.rls2\.type.*expected 'object', got 'array'"):
        codegen.build_dataset_read_contract_meta(spec)


@pytest.mark.parametrize(
    ("sibling", "diagnostic"),
    [
        ({"default": "user"}, "subject_type.default"),
        ({"type": "integer"}, "SubjectKind.type"),
        ({"not": {"enum": ["unknown"]}}, "subject_type.not"),
    ],
)
def test_dataset_read_checks_ref_siblings(sibling: dict[str, object], diagnostic: str) -> None:
    spec = json.loads((SPECS / "enterprise.json").read_text())
    schemas = spec["components"]["schemas"]
    props = schemas["RLSSubject"]["properties"]
    schemas["SubjectKind"] = props["subject_type"]
    props["subject_type"] = {"$ref": "#/components/schemas/SubjectKind", **sibling}

    with pytest.raises(ValueError, match=r"enterprise.*getDataset") as exc:
        codegen.build_dataset_read_contract_meta(spec, installation="enterprise")
    assert diagnostic in str(exc.value)


@pytest.mark.parametrize("installation", INSTALLATIONS)
def test_dataset_read_rejects_required_fields_on_join_operand_parent(installation: str) -> None:
    spec = json.loads((SPECS / f"{installation}.json").read_text())
    parent = spec["components"]["schemas"]["ConditionPartGeneric"]
    parent["properties"]["version"] = {"type": "string"}
    parent["required"] = ["version"]

    with pytest.raises(ValueError, match=rf"{installation}.*getDataset.*ConditionPartGeneric\.required.*version"):
        codegen.build_dataset_read_contract_meta(spec, installation=installation)


@pytest.mark.parametrize("additional", [False, {"type": "string"}])
def test_dataset_read_rejects_restricted_extras_on_join_operand_parent(additional: object) -> None:
    spec = json.loads((SPECS / "enterprise.json").read_text())
    spec["components"]["schemas"]["ConditionPartGeneric"]["additionalProperties"] = additional

    with pytest.raises(ValueError, match=r"enterprise.*getDataset.*ConditionPartGeneric\.additionalProperties"):
        codegen.build_dataset_read_contract_meta(spec, installation="enterprise")


@pytest.mark.parametrize("sibling", [{"enum": [{}]}, {"default": {}}])
def test_dataset_read_rejects_object_constraints_on_operand_refs(sibling: dict[str, object]) -> None:
    spec = json.loads((SPECS / "enterprise.json").read_text())
    branch = spec["components"]["schemas"]["ConditionPartGeneric"]["oneOf"][0]
    branch.update(sibling)

    with pytest.raises(ValueError, match=r"enterprise.*getDataset.*ConditionPartGeneric.*(enum|default)"):
        codegen.build_dataset_read_contract_meta(spec, installation="enterprise")


def test_dataset_read_emission_follows_the_response_projection(tmp_path: Path) -> None:
    spec = json.loads((SPECS / "enterprise.json").read_text())
    schemas = spec["components"]["schemas"]
    subject = schemas["RLSSubject"]["properties"]
    schemas["DisplayName"] = {"type": ["string", "null"]}
    subject["subject_name"] = {"$ref": "#/components/schemas/DisplayName", "default": None, "maxLength": 37}
    subject["future"] = {"type": "string"}
    path = tmp_path / "enterprise.json"
    path.write_text(json.dumps(spec))

    metadata = codegen.build_metadata({"enterprise": path})
    emitted = codegen.emit_dto(metadata)
    assert "subject_name: None | Annotated[str, Field(max_length=37)] = None" in emitted
    section = emitted.split("class DatasetRLS2SubjectReadDTO", 1)[1].split("class DatasetSectionsReadDTO", 1)[0]
    assert "managed_by: Literal[" in section
    assert "future:" not in section
    assert "virtual:" not in section


def test_dataset_read_rejects_different_installation_constraints(tmp_path: Path) -> None:
    spec = json.loads((SPECS / "enterprise.json").read_text())
    spec["components"]["schemas"]["SourceAvatarStrict"]["properties"]["title"]["minLength"] = 1
    path = tmp_path / "enterprise.json"
    path.write_text(json.dumps(spec))

    with pytest.raises(ValueError, match=r"getDataset.*enterprise.*yacloud"):
        codegen.build_metadata({"enterprise": path, "yacloud": SPECS / "yacloud.json"})


@pytest.mark.parametrize("installation", INSTALLATIONS)
def test_dataset_read_model_literals_and_defaults_follow_openapi(installation: str) -> None:
    schemas = json.loads((SPECS / f"{installation}.json").read_text())["components"]["schemas"]
    rule = get_type_hints(SavedRLSRule)
    subject = schemas["RLSSubject"]["properties"]["subject_type"]
    pattern = schemas["RLS2ConfigEntry"]["properties"]["pattern_type"]
    relation = schemas["AvatarRelation"]["properties"]
    operator = schemas["JoinCondition"]["properties"]["operator"]
    assert set(get_args(get_args(rule["subject_type"])[0])) == set(subject["enum"])
    assert set(get_args(rule["pattern_type"])) == set(pattern["enum"])
    assert SavedRLSRule(field_guid="f", subject_id="s").pattern_type == pattern["default"]
    assert set(get_args(get_args(get_type_hints(DatasetJoin)["join_type"])[0])) == set(relation["join_type"]["enum"])
    assert DatasetJoin(id="j").required is relation["required"]["default"]
    assert set(get_args(get_type_hints(DatasetJoinCondition)["operator"])) == set(operator["enum"])

    mapping = schemas["ConditionPartGeneric"]["discriminator"]["mapping"]
    tags = set()
    for model in get_args(JoinOperand):
        hints = get_type_hints(model)
        (tag,) = get_args(hints["calc_mode"])
        tags.add(tag)
        assert set(hints) <= set(schemas[mapping[tag].rsplit("/", 1)[-1]]["required"])
    assert tags == set(mapping)
