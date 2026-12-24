from __future__ import annotations

from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from scripts import update_specs
else:
    script = Path(__file__).resolve().parents[1] / "scripts" / "update_specs.py"
    module_spec = importlib.util.spec_from_file_location("sdk_update_specs", script)
    assert module_spec is not None
    assert module_spec.loader is not None
    update_specs = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = update_specs
    module_spec.loader.exec_module(update_specs)


CLOUD = "https://api.datalens.tech/json"
STAGING = "https://staging.enterprise.dev.datalens.tech/api/docs/swagger/json"
RELEASE = "https://enterprise.dev.datalens.tech/api/docs/swagger/json"


@pytest.mark.parametrize(
    ("argv", "urls"),
    [
        ([], {"yacloud": CLOUD, "enterprise": STAGING}),
        (["yacloud"], {"yacloud": CLOUD}),
        (["enterprise"], {"enterprise": STAGING}),
        (["--enterprise-source", "staging"], {"enterprise": STAGING}),
        (["enterprise", "--enterprise-source", "release"], {"enterprise": RELEASE}),
        (
            ["yacloud", "enterprise", "enterprise", "--enterprise-source", "release"],
            {"yacloud": CLOUD, "enterprise": RELEASE},
        ),
    ],
)
def test_download_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    urls: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(update_specs, "ROOT", tmp_path)
    for name, source in update_specs.SOURCES.items():
        monkeypatch.setitem(update_specs.SOURCES, name, replace(source, destination=tmp_path / f"{name}.json"))
    requested: list[str] = []

    def download(url: str) -> bytes:
        requested.append(url)
        return json.dumps({"source": url, "paths": {}}).encode()

    monkeypatch.setattr(update_specs, "download", download)
    assert update_specs.main(argv) == 0
    assert requested == list(urls.values())
    assert {p.stem for p in tmp_path.iterdir()} == set(urls)
    for name, url in urls.items():
        assert (tmp_path / f"{name}.json").read_text() == update_specs.format_spec({"source": url, "paths": {}})
    assert capsys.readouterr().out.count(": updated ") == len(urls)
    assert update_specs.main(argv) == 0
    assert capsys.readouterr().out.count(": unchanged ") == len(urls)


def test_failed_second_download_preserves_both_specs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sources = {
        name: replace(source, destination=tmp_path / f"{name}.json") for name, source in update_specs.SOURCES.items()
    }
    for source in sources.values():
        source.destination.write_text("original")
    monkeypatch.setattr(update_specs, "download", lambda url: b"{}" if url == CLOUD else b"invalid")
    with pytest.raises(update_specs.SpecUpdateError, match="enterprise: response is not valid JSON"):
        update_specs.update_specs([], sources=sources)
    assert all(source.destination.read_text() == "original" for source in sources.values())


def test_enterprise_source_requires_enterprise() -> None:
    with pytest.raises(SystemExit) as exc:
        update_specs.parse_args(["--enterprise-source", "release", "yacloud"])
    assert exc.value.code == 2
