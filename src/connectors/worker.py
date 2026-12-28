"""
Sync Worker
===========

Background thread that drives the connector poll / ingest loop.

Lifecycle:
    SyncWorker.start()   — launch the daemon thread (idempotent)
    SyncWorker.stop()    — signal the thread to exit gracefully

Per-connector sync cycle:
    1. Remove every connector whose creator has lost access.
    2. Call connector.poll() to get DocumentEvents since last run.
    3. For ADDED / MODIFIED: fetch bytes → write to a tmp folder → call
       doc_processor.ingest_document() (re-uses the same pipeline as
       manual uploads including chunking, embedding, and de-duplication).
    4. For DELETED: call db.connectors.retire_document().
    5. Update connectors.last_sync_at and last_error via db.
    6. Append a row to connector_sync_log.

A connector's configured ``sync_interval`` (seconds) is respected.
The worker sleeps in short bursts so stop() is responsive.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import config as app_config
from ..utils.logging_config import get_logger
from ..utils.scope import ALL_WORKSPACES
from .base import (
    MAX_FILE_BYTES,
    BaseConnector,
    DocumentEvent,
    DocumentSource,
    EventType,
)

if TYPE_CHECKING:
    from ..db import Database
    from ..rag.processor import DocumentProcessor
    from .registry import ConnectorRegistry

logger = get_logger(__name__)

_TICK = 5              # seconds between "is it time for this connector?" checks
_RETRY = 900           # seconds until a connector that could not sync is tried again
_REINGEST_TICK = 3600  # re-ingest loop check interval (1 hour)


def _item_key(source: DocumentSource) -> str:
    """What identifies a source's document; hashed, since the id may be a path on the server."""
    return hashlib.sha256(source.source_id.encode()).hexdigest()


class SyncWorker:
    """
    Daemon thread that polls all registered connectors and ingests changes.

    Usage::

        worker = SyncWorker(connector_registry, db, doc_processor)
        worker.start()
        ...
        worker.stop()
    """

    def __init__(self, registry: ConnectorRegistry, db: Database, doc_processor: DocumentProcessor) -> None:
        self._registry = registry
        self._db = db
        self._doc_processor = doc_processor
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._reingest_thread: threading.Thread | None = None
        self._next_run: dict[str, float] = {}   # connector_id → epoch seconds
        self._requested: set[str] = set()       # due now, at a user's request

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, name="connector-sync-worker", daemon=True
        )
        self._thread.start()
        if app_config.REINGEST_ENABLED:
            self._reingest_thread = threading.Thread(
                target=self._reingest_loop, name="connector-reingest-worker", daemon=True
            )
            self._reingest_thread.start()
            logger.info(f"[SyncWorker] Re-ingest loop enabled (max_age={app_config.REINGEST_MAX_AGE_HOURS}h)")
        logger.info("[SyncWorker] Started")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=15)
        if self._reingest_thread is not None:
            self._reingest_thread.join(timeout=15)
        logger.info("[SyncWorker] Stopped")

    # ------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            for connector in self._registry.all_instances():
                if self._stop_event.is_set():
                    break
                if self._is_due(connector):
                    try:
                        self._sync_one(connector)
                    except Exception:
                        logger.exception("[SyncWorker] Sync of %s failed", connector.connector_id)
            self._stop_event.wait(timeout=_TICK)

    def request_sync(self, connector_id: str) -> None:
        """Have the worker sync this connector on its next tick.

        Only the worker's own thread syncs, so no two syncs ever run at once.
        """
        self._requested.add(connector_id)

    def _is_due(self, connector: BaseConnector) -> bool:
        if connector.connector_id in self._requested:
            return True
        return time.monotonic() >= self._next_run.get(connector.connector_id, 0)

    def _sync_one(self, connector: BaseConnector) -> None:
        connector_id = connector.connector_id
        self._requested.discard(connector_id)
        self._next_run[connector_id] = time.monotonic() + _RETRY
        for removed in self._db.connectors.remove_abandoned():
            self._registry.remove(removed)
        # Asked of the database, not the registry, which another thread may not have updated.
        interval = self._db.connectors.interval(connector_id)
        if interval is None:
            return
        self._next_run[connector_id] = time.monotonic() + (interval or _RETRY)

        started = time.time()
        counts = {"added": 0, "updated": 0, "deleted": 0}
        error_msg: str | None = None

        log_id = self._db.connectors.start_sync_log(connector_id)
        try:
            events = connector.poll()
            for event in events:
                self._handle_event(connector, event, counts)
            if connector.has_pending():
                self._requested.add(connector_id)
        except Exception as exc:
            error_msg = str(exc)
            logger.exception("[SyncWorker] Connector %s error", connector_id)
        finally:
            self._db.connectors.finish_sync_log(log_id, counts, error_msg)
            self._db.connectors.set_sync_status(connector_id, error=error_msg)
            elapsed = time.time() - started
            logger.info(
                f"[SyncWorker] {connector.display_name}: "
                f"+{counts['added']} ~{counts['updated']} -{counts['deleted']} "
                f"in {elapsed:.1f}s"
                + (f" [error: {error_msg}]" if error_msg else "")
            )

    def _handle_event(
        self, connector: BaseConnector, event: DocumentEvent, counts: dict[str, int]
    ) -> None:
        if event.event_type == EventType.DELETED:
            self._handle_delete(connector, event.source)
            counts["deleted"] += 1
            return

        # ADDED or MODIFIED — fetch and ingest
        try:
            data = connector.fetch(event.source)
        except Exception as exc:  # noqa: BLE001 — daemon loop: one unreachable document must not stop the sync
            logger.warning(
                f"[SyncWorker] Could not fetch {event.source.filename}: {exc}"
            )
            return

        if len(data) > MAX_FILE_BYTES:
            logger.warning(
                f"[SyncWorker] Skipping {event.source.filename}: "
                f"larger than the {MAX_FILE_BYTES // 1024 // 1024}MB limit"
            )
            return

        try:
            # Ingest names the document after the file, so the file carries the real name.
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder, self._name_for(connector, event.source))
                path.write_bytes(data)
                success, message, doc_id = self._doc_processor.ingest_document(
                    str(path),
                    workspace_id=connector.workspace_id,
                    source_id=connector.connector_id or None,
                )
            if not success:
                logger.warning(f"[SyncWorker] Ingest failed for {event.source.filename}: {message}")
                return
            counts["added" if event.event_type == EventType.ADDED else "updated"] += 1
            logger.debug(f"[SyncWorker] Ingested {event.source.filename}: {message}")
            if doc_id is not None and connector.workspace_id:
                self._db.connectors.claim_document(
                    doc_id, connector.connector_id, _item_key(event.source),
                    scope=connector.workspace_id,
                )
        except Exception:
            logger.exception("[SyncWorker] Ingest error for %s", event.source.filename)

    def _name_for(self, connector: BaseConnector, source: DocumentSource) -> str:
        """The filename to ingest *source* under, which decides the document it replaces.

        Its file name, or a name nothing else can hold when another document has that one
        (an upload, or a file in another folder). A document keeps the one it was given; it
        is renamed when its file is.
        """
        name = os.path.basename(source.filename)
        if not name:
            raise ValueError("the source gave no file name")
        if not connector.workspace_id:
            return name
        item = _item_key(source)
        known = self._db.connectors.find_document(
            connector.connector_id, item, name, scope=connector.workspace_id
        )
        stem, extension = os.path.splitext(name)
        suffix = hashlib.sha256(f"{connector.connector_id}:{item}".encode()).hexdigest()[:8]
        unique = f"{stem} ({suffix}){extension}"
        if known in (name, unique):
            return known
        taken, _ = self._db.documents.exists(name, connector.workspace_id)
        chosen = unique if taken else name
        if known:
            self._db.connectors.rename_document(
                connector.connector_id, known, chosen, scope=connector.workspace_id
            )
        return chosen

    def _reingest_loop(self) -> None:
        """Periodically re-ingest documents older than REINGEST_MAX_AGE_HOURS."""
        while not self._stop_event.is_set():
            try:
                stale = self._db.documents.stale(
                    app_config.REINGEST_MAX_AGE_HOURS, scope=ALL_WORKSPACES
                )
                if stale:
                    logger.info(f"[SyncWorker] Re-ingesting {len(stale)} stale document(s)")
                for doc in stale:
                    if self._stop_event.is_set():
                        break
                    self._reingest_document(doc)
            except Exception:
                logger.exception("[SyncWorker] Re-ingest loop error")
            self._stop_event.wait(timeout=_REINGEST_TICK)

    def _reingest_document(self, doc: dict[str, Any]) -> None:
        filename = doc.get('filename', '')
        doc_id = doc.get('id')
        workspace_id = doc.get('workspace_id')
        try:
            success, message, _new_id = self._doc_processor.ingest_document(
                filename,
                workspace_id=workspace_id,
            )
            if success and doc_id is not None:
                self._db.documents.mark_ingested(doc_id)
                logger.debug(f"[SyncWorker] Re-ingested: {filename}")
            else:
                logger.warning(f"[SyncWorker] Re-ingest failed for {filename}: {message}")
        except Exception as exc:  # noqa: BLE001 — same — a re-ingest failure is per document and not per run
            logger.warning(f"[SyncWorker] Re-ingest error for {filename}: {exc}")

    def _handle_delete(self, connector: BaseConnector, source: DocumentSource) -> None:
        if not connector.workspace_id:
            logger.warning(
                f"[SyncWorker] Not deleting {source.filename}: connector "
                f"{connector.connector_id} has no workspace to bound the delete"
            )
            return
        try:
            deleted = self._db.connectors.retire_document(
                _item_key(source),
                os.path.basename(source.filename),
                source_id=connector.connector_id,
                deleted_by=connector.owner_user_id,
                scope=connector.workspace_id,
            )
            if deleted:
                logger.info(f"[SyncWorker] Deleted document: {source.filename}")
        except Exception as exc:  # noqa: BLE001 — same — a delete that fails is retried on the next poll
            logger.warning(f"[SyncWorker] Could not delete {source.filename}: {exc}")
