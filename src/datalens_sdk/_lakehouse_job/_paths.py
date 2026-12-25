"""Keep the configuration directory and every traversed parent open until copying finishes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import sys

from datalens_sdk.errors import DataLensValidationError

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    import msvcrt


@contextmanager
def open_root(root: Path, expected: os.stat_result | None) -> Iterator[JobSource]:
    with _open(root, expected or root.stat()) as source:
        if not source.is_directory:
            raise DataLensValidationError("Expected a YAML directory")
        yield source


@dataclass(frozen=True, slots=True)
class JobSource:
    path: Path
    file_descriptor: int
    info: os.stat_result

    @property
    def is_directory(self) -> bool:
        return stat.S_ISDIR(self.info.st_mode)

    def names(self) -> list[str]:
        return sorted(_list_directory(self))

    @contextmanager
    def child(self, name: str) -> Iterator[JobSource]:
        path = self.path / name
        info = _child_info(self, name)
        with _open(path, info, parent_descriptor=self.file_descriptor) as child:
            yield child


@contextmanager
def _open(
    path: Path,
    expected: os.stat_result,
    *,
    parent_descriptor: int | None = None,
) -> Iterator[JobSource]:
    _validate_entry(expected, path)
    file_descriptor = _open_handle(path, parent_descriptor)
    try:
        actual = os.fstat(file_descriptor)
        _validate_entry(actual, path)
        if not os.path.samestat(expected, actual):
            raise DataLensValidationError(f"Job file changed while opening: {path.name!r}")
        yield JobSource(path, file_descriptor, actual)
    finally:
        os.close(file_descriptor)


def _validate_entry(info: os.stat_result, path: Path) -> None:
    attributes = getattr(info, "st_file_attributes", 0) or 0
    if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise DataLensValidationError(f"Symlink inside Job module or changed path: {path.name!r}")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise DataLensValidationError(f"Expected a regular Job file or directory: {path.name!r}")


if sys.platform == "win32":
    # Open directories as well as files without following junctions or symlinks.
    # Omitting FILE_SHARE_DELETE keeps each parent pinned during traversal.
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _create = _kernel.CreateFileW
    _create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _create.restype = wintypes.HANDLE
    _GENERIC_READ = 0x80000000
    _SHARE_READ_WRITE = 0x03
    _OPEN_EXISTING = 3
    _BACKUP_SEMANTICS = 0x02000000
    _OPEN_REPARSE_POINT = 0x00200000

    def _list_directory(source: JobSource) -> list[str]:
        return os.listdir(source.path)

    def _child_info(parent: JobSource, name: str) -> os.stat_result:
        return (parent.path / name).lstat()

    def _open_handle(path: Path, parent_descriptor: int | None) -> int:
        handle = _create(
            str(path),
            _GENERIC_READ,
            _SHARE_READ_WRITE,
            None,
            _OPEN_EXISTING,
            _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT,
            None,
        )
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _kernel.CloseHandle(wintypes.HANDLE(handle))
            raise

else:

    def _list_directory(source: JobSource) -> list[str]:
        return os.listdir(source.file_descriptor)

    def _child_info(parent: JobSource, name: str) -> os.stat_result:
        return os.stat(name, dir_fd=parent.file_descriptor, follow_symlinks=False)

    def _open_handle(path: Path, parent_descriptor: int | None) -> int:
        flags = os.O_RDONLY | os.O_NOFOLLOW
        if parent_descriptor is None:
            return os.open(path, flags | os.O_DIRECTORY)
        return os.open(path.name, flags | os.O_NONBLOCK, dir_fd=parent_descriptor)
