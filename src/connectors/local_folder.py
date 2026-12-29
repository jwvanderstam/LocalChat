"""
Local Folder Connector
======================

Watches a local directory tree for new, modified, and deleted documents.

Uses ``watchdog`` when available (inotify on Linux, FSEvents on macOS,
ReadDirectoryChangesW on Windows) and falls back to stat-based polling
when watchdog is not installed.

Config keys:
    path          (required) Absolute path to the folder to watch.
    recursive     (optional, default true) Watch sub-directories.
    extensions    (optional) List of extensions to watch, e.g. [".pdf", ".docx"].
                  Empty list / omitted = all supported extensions.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from .. import config as app_config
from ..utils.logging_config import get_logger
from .base import (
    MAX_FILE_BYTES,
    BaseConnector,
    DocumentEvent,
    DocumentSource,
    EventType,
)

logger = get_logger(__name__)

# Snapshot: path → mtime used for polling fallback
_Snapshot = dict[str, float]


def _resolves_inside(path: str, root: str) -> str | None:
    """*root* resolved, when *path* resolves inside it; None otherwise.

    ``realpath`` first, so a symlink is judged by where it lands rather than where it
    sits; ``commonpath`` then compares whole path components, which ``startswith`` does
    not — ``/srv/docs-secret`` starts with ``/srv/docs`` and is a different directory.
    """
    try:
        resolved_root = os.path.realpath(root)
        # commonpath raises when the two share no anchor at all — a different
        # drive on Windows, or a relative path against an absolute one.
        if os.path.commonpath([os.path.realpath(path), resolved_root]) == resolved_root:
            return resolved_root
    except (OSError, ValueError):
        pass
    return None


def resolve_allowed_root(path: str) -> str | None:
    """Return the configured root *path* resolves inside, or None if none does.

    An empty allowlist returns None for every path: the connector type is disabled
    rather than unrestricted.
    """
    resolved = (_resolves_inside(path, root) for root in app_config.CONNECTOR_LOCAL_ROOTS)
    return next((root for root in resolved if root), None)


class LocalFolderConnector(BaseConnector):
    """Watches a local directory and emits events for changed files."""

    @property
    def connector_type(self) -> str:
        return "local_folder"

    @property
    def display_name(self) -> str:
        folder = self.config.get("path", "")
        return f"Local folder: {folder}"

    def validate_config(self) -> list[str]:
        errors: list[str] = []
        path = self.config.get("path", "").strip()
        if not path:
            errors.append("'path' is required")
            return errors
        allowed = resolve_allowed_root(path)
        if allowed is None:
            # One message for "outside the allowlist" and for "allowlist is empty",
            # and it names no path back to the caller: a differing response would
            # answer "does this directory exist on the server?" for any path asked
            # about.
            errors.append(
                "'path' is not inside a directory this installation allows "
                "(CONNECTOR_LOCAL_ROOTS)"
            )
        elif not os.path.isdir(path):
            errors.append(f"Directory does not exist: {path}")
        return errors

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _watched_extensions(self) -> set[str]:
        exts = self.config.get("extensions") or []
        if exts:
            return {e.lower() if e.startswith(".") else f".{e.lower()}" for e in exts}
        return set(app_config.SUPPORTED_EXTENSIONS)

    def _is_watched(self, path: str) -> bool:
        return Path(path).suffix.lower() in self._watched_extensions()

    def _watched_files(self, root: str, onerror: Callable[[OSError], None]) -> Iterator[str]:
        recursive = self.config.get("recursive", True)
        for dirpath, dirs, filenames in os.walk(root, onerror=onerror):
            if not recursive:
                dirs.clear()
            yield from filter(self._is_watched, (os.path.join(dirpath, name) for name in filenames))

    def _build_source(self, file_path: str) -> DocumentSource:
        stat = os.stat(file_path)
        return DocumentSource(
            source_id=file_path,
            filename=os.path.basename(file_path),
            last_modified=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            size_bytes=stat.st_size,
            metadata={"full_path": file_path},
        )

    def _allowed_folder(self) -> str:
        """The watched folder, asked again: it may have become a link out of the allowed roots.

        Raises OSError when it has, so that the poll fails and nothing counts as deleted.
        """
        folder = str(self.config.get("path", ""))
        if resolve_allowed_root(folder) is None:
            raise PermissionError("The watched folder is no longer inside an allowed directory")
        return folder

    def _scan(self, previous: _Snapshot) -> _Snapshot:
        """Scan the watched folder and return {path: mtime}.

        A file missing from the snapshot is reported as deleted, and what cannot be read has
        deleted nothing. So an unreadable watched folder raises OSError, and an unreadable
        subfolder or file keeps its entries from *previous*.
        """
        root = self._allowed_folder()
        snapshot: _Snapshot = {}

        def keep(error: OSError) -> None:
            unread = str(error.filename)
            if unread == root:
                raise error
            if isinstance(error, FileNotFoundError):
                return  # deleted since it was listed, or a dangling link
            logger.warning(f"[LocalFolder] Cannot read {unread}: {error.strerror}")
            snapshot.update({
                path: mtime for path, mtime in previous.items()
                if path == unread or path.startswith(os.path.join(unread, ""))
            })

        for path in self._watched_files(root, keep):
            try:
                mtime = os.stat(path).st_mtime
            except OSError as error:
                keep(error)
                continue
            if _resolves_inside(path, root):
                snapshot[path] = mtime
            else:
                logger.warning(f"[LocalFolder] Skipping a link out of the folder: {path}")
        return snapshot

    # ------------------------------------------------------------------
    # BaseConnector interface
    # ------------------------------------------------------------------

    def poll(self) -> list[DocumentEvent]:
        """Diff current snapshot against the stored one; return change events."""
        previous: _Snapshot = getattr(self, "_snapshot", {})
        root = self.config.get("path", "")
        device = os.stat(root).st_dev
        current = self._scan(previous)
        if os.stat(root).st_dev != device:
            raise OSError(f"{root} moved to another device during the scan")
        if previous and not current and device != self._device:
            raise OSError(f"{root} is empty and on another device: its volume is not mounted")

        events: list[DocumentEvent] = []

        for path, mtime in current.items():
            if path not in previous:
                events.append(DocumentEvent(EventType.ADDED, self._build_source(path)))
            elif mtime != previous[path]:
                events.append(DocumentEvent(EventType.MODIFIED, self._build_source(path)))

        for path in previous:
            if path not in current:
                events.append(DocumentEvent(
                    EventType.DELETED,
                    DocumentSource(source_id=path, filename=os.path.basename(path)),
                ))

        self._snapshot: _Snapshot = current
        self._device: int = device
        if events:
            logger.info(f"[LocalFolder] {len(events)} event(s) from {self.config.get('path')}")
        return events

    def fetch(self, source: DocumentSource) -> bytes:
        folder = self._allowed_folder()
        with open(source.source_id, "rb") as fh:
            # Judged after opening: a link can be turned between a check and an open. The
            # path must resolve inside, and to the very file that is open.
            real = os.path.realpath(source.source_id)
            inside = _resolves_inside(real, folder)
            if not inside or not os.path.samestat(os.fstat(fh.fileno()), os.lstat(real)):
                raise PermissionError(f"{source.filename} resolves outside the watched folder")
            # One byte past the limit is enough for the worker to refuse the file.
            return fh.read(MAX_FILE_BYTES + 1)
