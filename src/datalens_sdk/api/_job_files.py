"""Local snapshots live only until the create request has been accepted."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import time
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from datalens_sdk.errors import DataLensError, DataLensValidationError

_MAX_YAML = 32 << 10
_MAX_FILE = (5 << 30) - 1
_MAX_TOTAL = 10 << 30
_CHUNK = 1 << 20


def remaining_time(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Lakehouse Job submission timed out")
    return remaining


def read_config(path: Path) -> str:
    try:
        if not path.is_file():
            raise DataLensValidationError("config must be a regular YAML file")
        with path.open("rb") as source:
            data = source.read(_MAX_YAML + 1)
        if len(data) <= _MAX_YAML and (text := data.decode("utf-8")).strip():
            return text
    except UnicodeDecodeError:
        pass
    except OSError as exc:
        raise DataLensValidationError(f"Cannot read Job configuration {path}") from exc
    raise DataLensValidationError("Provide non-empty UTF-8 YAML of at most 32 KiB")


@dataclass(frozen=True, slots=True)
class Snapshot:
    file: Path
    size: int
    sha256: str


@dataclass
class PreparedFiles:
    metadata: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    by_hash: dict[str, Snapshot] = field(default_factory=dict)
    size: int = 0

    def add(
        self,
        group: str,
        path: str,
        snapshot: Snapshot,
    ) -> None:
        self.metadata.setdefault(group, []).append(
            {"path": path, "sha256": snapshot.sha256, "sizeBytes": str(snapshot.size)}
        )
        if snapshot.sha256 in self.by_hash:
            snapshot.file.unlink()
            return
        self.size += snapshot.size
        if self.size > _MAX_TOTAL:
            raise DataLensValidationError("Unique Job file content must fit within 10 GiB")
        self.by_hash[snapshot.sha256] = snapshot


@contextmanager
def prepare_files(
    root: Path,
    declarations: dict[str, list[str]],
    deadline: float,
) -> Iterator[PreparedFiles]:
    files = PreparedFiles()
    if not any(declarations.values()):
        yield files
        return
    with TemporaryDirectory(prefix="datalens-job-") as directory:
        snapshots = Path(directory).resolve()
        _prepare(files, root.resolve(strict=True), snapshots, declarations, deadline)
        yield files


def _prepare(
    files: PreparedFiles,
    root: Path,
    snapshots: Path,
    declarations: dict[str, list[str]],
    deadline: float,
) -> None:
    for group, names in declarations.items():
        for name in dict.fromkeys(names):
            target = snapshots / str(len(files.by_hash))
            try:
                snapshot = _snapshot(root, name, group == "localModules", target, deadline)
                files.add(group, name, snapshot)
            except TimeoutError:
                raise
            except (OSError, RuntimeError) as exc:
                raise DataLensValidationError(f"Cannot prepare Job file {name!r}: {exc}") from exc


def _resolve(root: Path, name: str) -> Path:
    path = Path(name)
    if not name.strip() or path.anchor or "\x00" in name or ".." in Path(os.path.normpath(name)).parts:
        raise DataLensValidationError(f"Expected a path relative to the YAML directory: {name!r}")
    current = root
    for part in path.parts:
        current = (current / part).resolve(strict=True)
        if not current.is_relative_to(root):
            raise DataLensValidationError(f"Job file leaves the YAML directory: {name!r}")
    return current


def _snapshot(
    root: Path,
    name: str,
    module: bool,
    target: Path,
    deadline: float,
) -> Snapshot:
    remaining_time(deadline)
    source = _resolve(root, name)
    if source.is_relative_to(target.parent):
        raise DataLensValidationError("Job files cannot refer to temporary snapshots")
    with target.open("xb") as file:
        writer = _SnapshotWriter(file)
        if module and (source.is_dir() or Path(name).suffix.lower() != ".zip"):
            with ZipFile(writer, "w") as archive:
                prefix = Path(os.path.normpath(name)).name
                for entry, member in _members(source, prefix, target.parent):
                    _add_member(archive, entry, member, deadline)
        else:
            _copy(source, writer.write, deadline)
        return Snapshot(target, writer.size, writer.digest.hexdigest())


class _SnapshotWriter:
    """Non-seekable so ZIP headers, compressed data and trailers are hashed in wire order."""

    def __init__(self, file: BinaryIO) -> None:
        self.file = file
        self.size = 0
        self.digest = hashlib.sha256()

    def write(self, data: bytes) -> int:
        self.size += len(data)
        if self.size > _MAX_FILE:
            raise DataLensValidationError("Prepared Job file must be smaller than 5 GiB")
        self.digest.update(data)
        return self.file.write(data)

    def flush(self) -> None:
        self.file.flush()

    def close(self) -> None:
        self.file.close()


def _members(
    path: Path,
    prefix: str,
    snapshots: Path,
) -> Iterator[tuple[Path, str]]:
    if path.is_symlink():
        raise DataLensValidationError(f"Symlink inside Job module: {path}")
    if not path.is_dir():
        yield path, prefix
        return
    for child in sorted(path.iterdir(), key=lambda item: item.name):
        if child != snapshots:
            yield from _members(child, f"{prefix}/{child.name}" if prefix else child.name, snapshots)


def _add_member(
    archive: ZipFile,
    path: Path,
    name: str,
    deadline: float,
) -> None:
    info = ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    info.compress_type = ZIP_DEFLATED
    info.file_size = path.stat().st_size
    with archive.open(info, "w") as entry:
        _copy(path, entry.write, deadline)


def _copy(
    source: Path,
    write: Callable[[bytes], int],
    deadline: float,
) -> None:
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise DataLensValidationError(f"Expected a regular Job file: {source}")
    if info.st_size > _MAX_FILE:
        raise DataLensValidationError(f"Job file must be smaller than 5 GiB: {source}")
    with source.open("rb") as file:
        if not os.path.samestat(info, os.fstat(file.fileno())):
            raise DataLensError(f"Job file changed while opening: {source}")
        while chunk := file.read(_CHUNK):
            remaining_time(deadline)
            write(chunk)
