from __future__ import annotations

import json
from pathlib import Path

import pytest

from datalens_sdk import codegen

SPEC = Path(__file__).resolve().parents[1] / "spec"


@pytest.mark.parametrize(
    ("schema", "message"),
    [
        ("GetWizardChartV1Args", "Wizard schema fingerprint"),
        ("EntryLocationIdentifiers", "Dashboard V2 schema closure|Wizard schema fingerprint"),
        ("GetDashboardV2Args", "Dashboard V2 schema closure"),
        ("GetChartScreenshotArgs", "Screenshot schemas"),
        ("GetStateArgs", "entryState schemas"),
    ],
)
def test_shared_generation_rejects_unknown_enterprise_fields(tmp_path: Path, schema: str, message: str) -> None:
    enterprise = json.loads((SPEC / "enterprise.json").read_text())
    enterprise["components"]["schemas"][schema]["properties"]["futureFlag"] = {"type": "boolean"}
    path = tmp_path / "enterprise.json"
    path.write_text(json.dumps(enterprise))
    with pytest.raises(ValueError, match=message):
        codegen.write_outputs(tmp_path, codegen.build_metadata({"enterprise": path, "yacloud": SPEC / "yacloud.json"}))
    assert not (tmp_path / codegen.PACKAGE_DIR / "_generated" / "installations.json").exists()


def test_shared_generation_keeps_installation_contracts(tmp_path: Path) -> None:
    metadata = codegen.build_metadata({"enterprise": SPEC / "enterprise.json", "yacloud": SPEC / "yacloud.json"})
    before = json.dumps(metadata["installations"], sort_keys=True)
    codegen.write_outputs(tmp_path, metadata)
    generated = tmp_path / codegen.PACKAGE_DIR / "_generated"
    assert (generated / "dto.py").is_file()
    assert not (generated / "enterprise_dto.py").exists()
    assert json.dumps(metadata["installations"], sort_keys=True) == before
