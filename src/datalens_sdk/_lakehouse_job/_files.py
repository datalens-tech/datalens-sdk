"""Local snapshots live only until the create request has been accepted."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
import logging
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from datalens_sdk._lakehouse_job._deadline import remaining
from datalens_sdk._lakehouse_job._paths import JobSource, open_root
from datalens_sdk.domain.specs.lakehouse_job import JobFileDeclarations, JobFileMetadata, JobFilesMetadata
from datalens_sdk.errors import DataLensError, DataLensValidationError

_LOGGER = logging.getLogger(__name__)
_MAX_YAML = 32 << 10
_MAX_FILE = (5 << 30) - 1
_MAX_TOTAL = 10 << 30
_CHUNK = 1 << 20
_MAX_SYMLINKS = 8  # Match os.Root in the CLI.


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
    name: str
    file: Path
    size: int
    sha256: str

    @contextmanager
    def open_chunks(self, deadline: float) -> Iterator[Iterator[bytes]]:
        # The submitting thread owns the file even when a transport abandons
        # its iterator or stalls with the last chunk still in flight.
        with self.file.open("rb") as source:
            yield _chunks(source, deadline)


def _chunks(source: BinaryIO, deadline: float) -> Iterator[bytes]:
    while chunk := source.read(_CHUNK):
        remaining(deadline)
        yield chunk


@dataclass
class PreparedFiles:
    metadata: JobFilesMetadata = field(default_factory=JobFilesMetadata)
    by_hash: dict[str, Snapshot] = field(default_factory=dict)
    size: int = 0

    def add(self, snapshot: Snapshot) -> JobFileMetadata:
        if snapshot.sha256 in self.by_hash:
            snapshot.file.unlink()
        else:
            self.size += snapshot.size
            if self.size > _MAX_TOTAL:
                raise DataLensValidationError("Unique Job file content must fit within 10 GiB")
            self.by_hash[snapshot.sha256] = snapshot
        return JobFileMetadata(snapshot.name, snapshot.sha256, snapshot.size)

    def find_by_sha256(self, sha256: str) -> Snapshot | None:
        return self.by_hash.get(sha256.lower())


@contextmanager
def prepare_files(
    root: Path,
    declarations: JobFileDeclarations,
    deadline: float,
    *,
    root_info: os.stat_result | None = None,
) -> Iterator[PreparedFiles]:
    files = PreparedFiles()
    if not declarations.inputs and not declarations.modules:
        yield files
        return
    with _snapshot_directory() as directory:
        try:
            base = root.resolve(strict=True)
            with open_root(base, root_info) as directory_source:
                source = _Sources(directory_source, directory, deadline)
                files.metadata = JobFilesMetadata(
                    inputs=source.prepare(files, declarations.inputs, module=False),
                    modules=source.prepare(files, declarations.modules, module=True),
                )
        except TimeoutError:
            raise
        except (OSError, RuntimeError) as exc:
            raise DataLensValidationError(f"Cannot prepare Job files: {exc}") from exc
        yield files


@contextmanager
def _snapshot_directory() -> Iterator[Path]:
    try:
        directory = TemporaryDirectory(prefix="datalens-job-")
    except OSError as exc:
        raise DataLensError("Cannot create a temporary directory for Job files") from exc
    try:
        yield Path(directory.name).resolve()
    finally:
        try:
            directory.cleanup()
        except OSError:
            # Create may already have succeeded. Retrying would use a new key.
            _LOGGER.warning("Cannot remove temporary Job files in %s", directory.name)


@dataclass(frozen=True)
class _Sources:
    root: JobSource
    snapshots: Path
    deadline: float

    def prepare(
        self,
        files: PreparedFiles,
        names: tuple[str, ...],
        *,
        module: bool,
    ) -> tuple[JobFileMetadata, ...]:
        result = []
        for name in dict.fromkeys(names):
            remaining(self.deadline)
            target = self.snapshots / str(len(files.by_hash))
            snapshot = self.snapshot(name, target, module=module)
            result.append(files.add(snapshot))
        return tuple(result)

    def snapshot(
        self,
        name: str,
        target: Path,
        *,
        module: bool,
    ) -> Snapshot:
        with self.open_source(name) as source, target.open("xb") as file:
            writer = _SnapshotWriter(file)
            if module and (source.is_directory or not name.lower().endswith(".zip")):
                self.archive(source, Path(os.path.normpath(name)).name, writer)
            else:
                _copy(source.file_descriptor, writer.write, self.deadline)
        return Snapshot(name, target, writer.size, writer.digest.hexdigest())

    @contextmanager
    def open_source(self, name: str) -> Iterator[JobSource]:
        # Resolve allowed aliases first, then reopen every component under the pinned root.
        source = _resolve(self.root.path, name)
        if source.is_relative_to(self.snapshots):
            raise DataLensValidationError("Job files cannot refer to temporary snapshots")
        with ExitStack() as stack:
            node = self.root
            for part in source.relative_to(self.root.path).parts:
                node = stack.enter_context(node.child(part))
            yield node

    def archive(
        self,
        source: JobSource,
        prefix: str,
        writer: _SnapshotWriter,
    ) -> None:
        with ZipFile(writer, "w") as archive:
            self.add_tree(archive, source, prefix, self.snapshots.stat())

    def add_tree(
        self,
        archive: ZipFile,
        source: JobSource,
        name: str,
        excluded: os.stat_result,
    ) -> None:
        remaining(self.deadline)
        if not source.is_directory:
            _add_member(archive, source.file_descriptor, name, self.deadline)
        elif not os.path.samestat(source.info, excluded):
            for part in source.names():
                with source.child(part) as child:
                    self.add_tree(archive, child, f"{name}/{part}" if name else part, excluded)


def _resolve(root: Path, name: str) -> Path:
    if not name.strip() or ".." in Path(os.path.normpath(name)).parts:
        raise DataLensValidationError(f"Expected a path relative to the YAML directory: {name!r}")
    pending = deque(_relative_parts(name))
    current = root
    symlink_count = 0
    while pending:
        candidate = _next_path(root, current, pending.popleft())
        info = candidate.lstat()
        if stat.S_ISLNK(info.st_mode):
            symlink_count += 1
            if symlink_count > _MAX_SYMLINKS:
                raise DataLensValidationError(f"Too many symbolic links in Job path: {name!r}")
            pending.extendleft(reversed(_relative_parts(os.readlink(candidate))))
        else:
            if pending and not stat.S_ISDIR(info.st_mode):
                raise DataLensValidationError(f"Expected a directory: {candidate.name!r}")
            current = candidate
    return current


def _relative_parts(name: str) -> list[str]:
    if Path(name).anchor or "\x00" in name:
        raise DataLensValidationError(f"Expected a path relative to the YAML directory: {name!r}")
    if os.name == "nt" and ":" in name:
        raise DataLensValidationError("Job paths cannot name Windows alternate data streams")
    # Keep trailing separators and dots. Even before '..' a component must be a directory.
    if os.altsep:
        name = name.replace(os.altsep, os.sep)
    return name.split(os.sep)


def _next_path(
    root: Path,
    current: Path,
    part: str,
) -> Path:
    if part in ("", "."):
        return current
    if part != "..":
        return current / part
    if current == root:
        raise DataLensValidationError("Job file leaves the YAML directory")
    return current.parent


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


def _add_member(
    archive: ZipFile,
    file_descriptor: int,
    name: str,
    deadline: float,
) -> None:
    info = ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    info.compress_type = ZIP_DEFLATED
    info.file_size = os.fstat(file_descriptor).st_size
    with archive.open(info, "w") as entry:
        _copy(file_descriptor, entry.write, deadline)


def _copy(
    file_descriptor: int,
    write: Callable[[bytes], int],
    deadline: float,
) -> None:
    info = os.fstat(file_descriptor)
    if not stat.S_ISREG(info.st_mode):
        raise DataLensValidationError("Expected a regular Job file")
    if info.st_size > _MAX_FILE:
        raise DataLensValidationError("Job file must be smaller than 5 GiB")
    while chunk := os.read(file_descriptor, _CHUNK):
        remaining(deadline)
        write(chunk)
