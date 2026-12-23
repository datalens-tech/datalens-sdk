import ast
import json
from pathlib import Path
from typing import cast

import pytest

from datalens_sdk import codegen

ROOT = Path(__file__).resolve().parents[1]


def _load_spec(name: str) -> dict[str, object]:
    return cast(dict[str, object], json.loads((ROOT / "spec" / f"{name}.json").read_text()))


def _write_spec(tmp_path: Path, spec: dict[str, object], name: str) -> Path:
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(spec))
    return path


def _move_result_schema(spec: dict[str, object]) -> dict[str, object]:
    schemas = cast(dict[str, dict[str, object]], cast(dict[str, object], spec["components"])["schemas"])
    return schemas["MoveEntryResultEntry"]


def test_build_metadata_preserves_empty_installation_mapping() -> None:
    assert codegen.build_metadata({}) == {"installations": {}}


@pytest.mark.parametrize("installation", ["enterprise", "yacloud", None])
def test_entry_move_dto_block_preserves_top_level_class_spacing(installation: str | None) -> None:
    installations = {} if installation is None else {installation: ROOT / "spec" / f"{installation}.json"}
    generated = codegen.emit_dto(codegen.build_metadata(installations))
    lines = generated.splitlines()

    for node in ast.parse(generated).body:
        if isinstance(node, ast.ClassDef) and node.name in {"MoveEntryResultEntryReadDTO", "EntryRenameDTO"}:
            assert lines[node.lineno - 3 : node.lineno - 1] == ["", ""], node.name


def test_entry_move_read_dto_follows_openapi(tmp_path: Path) -> None:
    spec = _load_spec("yacloud")
    properties = cast(dict[str, dict[str, object]], _move_result_schema(spec)["properties"])
    properties["futureField"] = {"type": "string"}
    generated = codegen.emit_dto(codegen.build_metadata({"yacloud": _write_spec(tmp_path, spec, "yacloud")}))
    block = generated.split("class MoveEntryResultEntryReadDTO", 1)[1].split("class EntryRenameDTO", 1)[0]

    assert "future_field: str" in block
    assert "scope: str" in block
    assert "Literal[" not in block
    assert "extra='ignore'" in block


def test_entry_move_codegen_rejects_installation_schema_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(codegen.NAMESPACES, "other", codegen.NAMESPACES["yacloud"])
    installations: dict[str, Path] = {}
    for name in ("other", "yacloud"):
        spec = _load_spec("yacloud")
        if name == "other":
            properties = cast(dict[str, dict[str, object]], _move_result_schema(spec)["properties"])
            properties["futureField"] = {"type": "string"}
        installations[name] = _write_spec(tmp_path, spec, name)

    with pytest.raises(ValueError, match="moveFolderEntry schemas differ"):
        codegen.build_metadata(installations)


def test_enterprise_rejects_partial_folder_routes(tmp_path: Path) -> None:
    spec = _load_spec("enterprise")
    cast(dict[str, object], spec["paths"])["/rpc/listDirectory"] = {}
    with pytest.raises(ValueError, match="moveFolderEntry is missing"):
        codegen.build_metadata({"enterprise": _write_spec(tmp_path, spec, "enterprise")})


def test_entry_move_codegen_rejects_missing_installation_route(tmp_path: Path) -> None:
    spec = _load_spec("yacloud")
    paths = cast(dict[str, object], spec["paths"])
    del paths["/rpc/moveFolderEntry"]

    with pytest.raises(ValueError, match="moveFolderEntry is missing"):
        codegen.build_metadata({"yacloud": _write_spec(tmp_path, spec, "yacloud")})
