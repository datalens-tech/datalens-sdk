"""Local snapshots live only until the create request has been accepted."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import time
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from datalens_sdk.domain.specs.lakehouse_job import JobFileDeclarations, JobFileMetadata, JobFilesMetadata
from datalens_sdk.errors import DataLensJobTimeoutError, DataLensValidationError

_MAX_YAML = 32 << 10
_MAX_FILE = (5 << 30) - 1
_MAX_TOTAL = 10 << 30
_CHUNK = 1 << 20


def remaining_time(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DataLensJobTimeoutError("Lakehouse Job submission timed out")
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
    metadata: JobFilesMetadata = field(default_factory=JobFilesMetadata)
    by_hash: dict[str, Snapshot] = field(default_factory=dict)
    size: int = 0

    def add(
        self,
        path: str,
        snapshot: Snapshot,
    ) -> JobFileMetadata:
        if snapshot.sha256 in self.by_hash:
            snapshot.file.unlink()
        else:
            self.size += snapshot.size
            if self.size > _MAX_TOTAL:
                raise DataLensValidationError("Unique Job file content must fit within 10 GiB")
            self.by_hash[snapshot.sha256] = snapshot
        return JobFileMetadata(path, snapshot.sha256, snapshot.size)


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
    with TemporaryDirectory(prefix="datalens-job-") as directory:
        try:
            base = root.resolve(strict=True)
            with _open_root(base, root_info) as fd:
                source = _Sources(base, fd, Path(directory).resolve(), deadline)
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
def _open_root(root: Path, expected: os.stat_result | None) -> Iterator[int]:
    if os.open not in os.supports_dir_fd or os.listdir not in os.supports_fd or not hasattr(os, "O_NOFOLLOW"):
        raise DataLensValidationError("Local Job files require descriptor-relative filesystem access")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if expected is not None and not os.path.samestat(expected, os.fstat(fd)):
            raise DataLensValidationError("The YAML directory changed during Job preparation")
        yield fd
    finally:
        os.close(fd)


@dataclass(frozen=True)
class _Sources:
    root: Path
    fd: int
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
            remaining_time(self.deadline)
            target = self.snapshots / str(len(files.by_hash))
            with self.open_source(name) as source, target.open("xb") as file:
                writer = _SnapshotWriter(file)
                if module and (stat.S_ISDIR(os.fstat(source).st_mode) or Path(name).suffix.lower() != ".zip"):
                    self.archive(source, Path(os.path.normpath(name)).name, writer)
                else:
                    _copy(source, writer.write, self.deadline)
                result.append(files.add(name, Snapshot(target, writer.size, writer.digest.hexdigest())))
        return tuple(result)

    @contextmanager
    def open_source(self, name: str) -> Iterator[int]:
        # Resolve allowed aliases first, then reopen every component under the pinned root.
        source = _resolve(self.root, name)
        if source.is_relative_to(self.snapshots):
            raise DataLensValidationError("Job files cannot refer to temporary snapshots")
        with ExitStack() as stack:
            fd = self.fd
            for part in source.relative_to(self.root).parts:
                fd = stack.enter_context(_open_child(fd, part))
            yield fd

    def archive(
        self,
        source: int,
        prefix: str,
        writer: _SnapshotWriter,
    ) -> None:
        with ZipFile(writer, "w") as archive:
            self.add_tree(archive, source, prefix, self.snapshots.stat())

    def add_tree(
        self,
        archive: ZipFile,
        source: int,
        name: str,
        excluded: os.stat_result,
    ) -> None:
        remaining_time(self.deadline)
        info = os.fstat(source)
        if not stat.S_ISDIR(info.st_mode):
            _add_member(archive, source, name, self.deadline)
        elif not os.path.samestat(info, excluded):
            for part in sorted(os.listdir(source)):
                with _open_child(source, part) as child:
                    self.add_tree(archive, child, f"{name}/{part}" if name else part, excluded)


@contextmanager
def _open_child(parent: int, name: str) -> Iterator[int]:
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if stat.S_ISLNK(info.st_mode):
        raise DataLensValidationError(f"Symlink inside Job module or changed path: {name!r}")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise DataLensValidationError(f"Expected a regular Job file or directory: {name!r}")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        if not os.path.samestat(info, os.fstat(fd)):
            raise DataLensValidationError(f"Job file changed while opening: {name!r}")
        yield fd
    finally:
        os.close(fd)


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
    path: int,
    name: str,
    deadline: float,
) -> None:
    info = ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    info.compress_type = ZIP_DEFLATED
    info.file_size = os.fstat(path).st_size
    with archive.open(info, "w") as entry:
        _copy(path, entry.write, deadline)


def _copy(
    source: int,
    write: Callable[[bytes], int],
    deadline: float,
) -> None:
    info = os.fstat(source)
    if not stat.S_ISREG(info.st_mode):
        raise DataLensValidationError("Expected a regular Job file")
    if info.st_size > _MAX_FILE:
        raise DataLensValidationError("Job file must be smaller than 5 GiB")
    while chunk := os.read(source, _CHUNK):
        remaining_time(deadline)
        write(chunk)
