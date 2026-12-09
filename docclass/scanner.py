"""Folder scanner: discovers candidate documents in ONE user-selected folder.

Read-only. Symlinks are not followed by default so the scan cannot escape the
selected folder. Designed so other sources (shared folders, SharePoint, ...)
can later provide the same `DiscoveredFile` records.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .config import ScanSettings
from .extraction import SUPPORTED_EXTENSIONS


@dataclass(frozen=True)
class DiscoveredFile:
    path: Path            # absolute, resolved
    relative_path: str    # relative to the scanned root
    supported: bool
    size_bytes: int
    modified_ts: float


class ScanError(Exception):
    pass


def _is_hidden(path: Path) -> bool:
    if path.name.startswith("."):
        return True
    try:  # Windows hidden attribute
        return bool(os.stat(path).st_file_attributes & 0x2)  # FILE_ATTRIBUTE_HIDDEN
    except (AttributeError, OSError):
        return False


def _is_temp_file(path: Path) -> bool:
    # Office lock/owner files ("~$report.docx") and editor temp files.
    return path.name.startswith("~$") or path.suffix.lower() in {".tmp", ".swp"}


def scan_folder(root: Path | str, settings: ScanSettings, exclude: list[Path] | None = None) -> list[DiscoveredFile]:
    root = Path(root).expanduser()
    if not root.exists():
        raise ScanError(f"Folder does not exist: {root}")
    if not root.is_dir():
        raise ScanError(f"Not a folder: {root}")
    root = root.resolve()
    excluded = [p.resolve() for p in exclude or []]
    files = sorted(_walk(root, root, settings, excluded), key=lambda f: f.relative_path.lower())
    if not settings.report_unsupported_files:
        files = [f for f in files if f.supported]
    return files


def _walk(root: Path, folder: Path, settings: ScanSettings, excluded: list[Path]) -> Iterator[DiscoveredFile]:
    try:
        entries = list(os.scandir(folder))
    except PermissionError:
        return
    for entry in entries:
        path = Path(entry.path)
        if any(path == ex or ex in path.parents for ex in excluded):
            continue
        if not settings.include_hidden and _is_hidden(path):
            continue
        if entry.is_symlink() and not settings.follow_symlinks:
            continue
        if entry.is_dir(follow_symlinks=settings.follow_symlinks):
            if settings.recursive:
                yield from _walk(root, path, settings, excluded)
            continue
        if not entry.is_file(follow_symlinks=settings.follow_symlinks) or _is_temp_file(path):
            continue
        resolved = path.resolve()
        if settings.follow_symlinks and root not in resolved.parents:
            continue  # never leave the selected folder
        st = entry.stat(follow_symlinks=settings.follow_symlinks)
        yield DiscoveredFile(
            path=resolved,
            relative_path=str(path.relative_to(root)),
            supported=path.suffix.lower() in SUPPORTED_EXTENSIONS,
            size_bytes=st.st_size,
            modified_ts=st.st_mtime,
        )
