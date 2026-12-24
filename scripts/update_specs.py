from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import json
from pathlib import Path
import sys
from typing import cast
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class SpecSource:
    url: str
    destination: Path


@dataclass(frozen=True)
class UpdateResult:
    installation: str
    destination: Path
    changed: bool


ENTERPRISE_URLS = {
    "staging": "https://staging.enterprise.dev.datalens.tech/api/docs/swagger/json",
    "release": "https://enterprise.dev.datalens.tech/api/docs/swagger/json",
}

SOURCES: dict[str, SpecSource] = {
    "yacloud": SpecSource(
        url="https://api.datalens.tech/json",
        destination=ROOT / "spec" / "yacloud.json",
    ),
    "enterprise": SpecSource(
        url=ENTERPRISE_URLS["staging"],
        destination=ROOT / "spec" / "enterprise.json",
    ),
}


class SpecUpdateError(RuntimeError):
    pass


def download(url: str) -> bytes:
    try:
        with urlopen(url, timeout=30) as response:
            return cast(bytes, response.read())
    except HTTPError as error:
        raise SpecUpdateError(f"{url}: HTTP {error.code}") from error
    except URLError as error:
        raise SpecUpdateError(f"{url}: {error.reason}") from error
    except OSError as error:
        raise SpecUpdateError(f"{url}: {error}") from error


def parse_spec(payload: bytes, *, installation: str) -> dict[str, object]:
    try:
        document = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise SpecUpdateError(f"{installation}: response is not valid JSON") from error
    if not isinstance(document, dict):
        raise SpecUpdateError(f"{installation}: response must be a JSON object")
    return cast(dict[str, object], document)


def format_spec(document: Mapping[str, object]) -> str:
    return json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def update_specs(
    installations: Sequence[str],
    *,
    sources: Mapping[str, SpecSource] = SOURCES,
) -> list[UpdateResult]:
    selected = list(dict.fromkeys(installations or sources))
    # Validate every download before replacing either checked-in specification.
    formatted_specs = {
        name: format_spec(parse_spec(download(sources[name].url), installation=name)) for name in selected
    }

    results: list[UpdateResult] = []
    for installation in selected:
        source = sources[installation]
        formatted = formatted_specs[installation]
        current = source.destination.read_text(encoding="utf-8") if source.destination.exists() else None
        changed = current != formatted
        if changed:
            source.destination.write_text(formatted, encoding="utf-8")
        results.append(UpdateResult(installation=installation, destination=source.destination, changed=changed))
    return results


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    def installation(value: str) -> str:
        if value in SOURCES:
            return value
        choices = ", ".join(repr(name) for name in sorted(SOURCES))
        raise argparse.ArgumentTypeError(f"invalid choice: {value!r} (choose from {choices})")

    parser = argparse.ArgumentParser(description="Download and normalize DataLens OpenAPI specifications.")
    parser.add_argument(
        "--enterprise-source",
        choices=tuple(ENTERPRISE_URLS),
        help="download Enterprise from the selected environment (default for enterprise: staging)",
    )
    parser.add_argument(
        "installations",
        nargs="*",
        type=installation,
        metavar="{" + ",".join(sorted(SOURCES)) + "}",
        help="installations to update (default: yacloud and enterprise)",
    )
    args = parser.parse_args(argv)
    if args.enterprise_source:
        if not args.installations:
            args.installations = ["enterprise"]
        elif "enterprise" not in args.installations:
            parser.error("--enterprise-source requires the enterprise installation")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    sources = SOURCES.copy()
    if args.enterprise_source:
        sources["enterprise"] = replace(sources["enterprise"], url=ENTERPRISE_URLS[args.enterprise_source])
    try:
        results = update_specs(args.installations, sources=sources)
    except SpecUpdateError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    for result in results:
        status = "updated" if result.changed else "unchanged"
        print(f"{result.installation}: {status} {result.destination.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
