"""
Unit tests for the connectors package (Feature 4.3).

Covers:
- LocalFolderConnector: scan, poll (added/modified/deleted), fetch, validate_config
- WebhookConnector: push_event validation, poll drains queue, fetch via URL
- ConnectorRegistry: add, get, remove, available_types, unknown type raises
- SyncWorker: _is_due, _handle_delete, _handle_event (added/modified), oversized file skipped
"""

import hashlib
import os
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest

from src import config as app_config
from src.connectors.base import DocumentEvent, DocumentSource, EventType
from src.connectors.local_folder import LocalFolderConnector
from src.connectors.registry import ConnectorRegistry
from src.connectors.webhook import WebhookConnector
from src.connectors.worker import SyncWorker

# ---------------------------------------------------------------------------
# LocalFolderConnector
# ---------------------------------------------------------------------------

class TestLocalFolderConnector:

    @pytest.fixture(autouse=True)
    def _the_test_folder_is_allowed(self, tmp_path):
        # Its own patcher: a test that calls monkeypatch.undo() keeps the allowed root.
        with pytest.MonkeyPatch.context() as patch_config:
            patch_config.setattr(app_config, "CONNECTOR_LOCAL_ROOTS", [str(tmp_path)])
            yield

    def _make(self, path, recursive=True, extensions=None):
        cfg = {"path": path, "recursive": recursive}
        if extensions:
            cfg["extensions"] = extensions
        return LocalFolderConnector(cfg)

    def test_connector_type(self, tmp_path):
        c = self._make(str(tmp_path))
        assert c.connector_type == "local_folder"

    def test_display_name_contains_path(self, tmp_path):
        c = self._make(str(tmp_path))
        assert str(tmp_path) in c.display_name

    def test_validate_config_missing_path(self):
        c = LocalFolderConnector({})
        errors = c.validate_config()
        assert any("path" in e for e in errors)

    def test_validate_config_nonexistent_dir(self, tmp_path):
        c = LocalFolderConnector({"path": str(tmp_path / "nope")})
        errors = c.validate_config()
        assert errors

    def test_validate_config_valid(self, tmp_path, monkeypatch):
        # CONNECTOR_LOCAL_ROOTS is empty by default, which disables the connector
        # type outright (audit C4). A valid config therefore means "inside a root
        # the installation configured", and the test has to configure one.
        monkeypatch.setattr("src.config.CONNECTOR_LOCAL_ROOTS", [str(tmp_path)])
        c = self._make(str(tmp_path))
        assert c.validate_config() == []

    def test_a_folder_unreadable_for_one_poll_deletes_nothing(self, tmp_path):
        folder, away = tmp_path / "docs", tmp_path / "away"
        folder.mkdir()
        (folder / "a.txt").write_text("a")
        c = self._make(str(folder))
        assert [e.event_type for e in c.poll()] == [EventType.ADDED]
        folder.rename(away)
        with pytest.raises(OSError):
            c.poll()
        away.rename(folder)
        assert c.poll() == []

    def test_an_unreadable_subfolder_keeps_its_files_and_stops_nothing_else(
        self, tmp_path, monkeypatch
    ):
        locked = tmp_path / "locked"
        locked.mkdir()
        (locked / "kept.txt").write_text("k")
        gone = tmp_path / "gone.txt"
        gone.write_text("g")
        c = self._make(str(tmp_path))
        c.poll()
        scandir = os.scandir

        def refuse(path):
            if str(path) == str(locked):
                raise PermissionError(13, "Permission denied", str(path))
            return scandir(path)

        monkeypatch.setattr(os, "scandir", refuse)
        gone.unlink()
        (tmp_path / "new.txt").write_text("n")
        during = [(e.event_type, e.source.filename) for e in c.poll()]
        monkeypatch.undo()
        (locked / "kept.txt").unlink()
        after = [(e.event_type, e.source.filename) for e in c.poll()]
        assert (during, after) == (
            [(EventType.ADDED, "new.txt"), (EventType.DELETED, "gone.txt")],
            [(EventType.DELETED, "kept.txt")],
        )

    @pytest.mark.skipif(not os.path.isdir("/dev/shm"), reason="needs a second filesystem")
    def test_an_empty_mount_point_left_by_a_lost_volume_deletes_nothing(self, tmp_path, monkeypatch):
        # The stand-in for the lost volume is a link to another filesystem.
        monkeypatch.setattr(app_config, "CONNECTOR_LOCAL_ROOTS", [str(tmp_path), "/dev/shm"])
        volume, mount = tmp_path / "volume", tmp_path / "mount"
        volume.mkdir()
        (volume / "a.txt").write_text("a")
        mount.symlink_to(volume)
        c = self._make(str(mount))
        c.poll()
        with tempfile.TemporaryDirectory(dir="/dev/shm") as other:
            mount.unlink()
            mount.symlink_to(other)
            with pytest.raises(OSError, match="not mounted"):
                c.poll()
            mount.unlink()
        mount.symlink_to(volume)
        assert c.poll() == []
        (volume / "a.txt").unlink()
        assert [e.event_type for e in c.poll()] == [EventType.DELETED]

    @pytest.mark.skipif(not os.path.isdir("/dev/shm"), reason="needs a second filesystem")
    def test_a_volume_lost_during_the_scan_deletes_nothing(self, tmp_path, monkeypatch):
        monkeypatch.setattr(app_config, "CONNECTOR_LOCAL_ROOTS", [str(tmp_path), "/dev/shm"])
        volume, mount = tmp_path / "volume", tmp_path / "mount"
        volume.mkdir()
        (volume / "a.txt").write_text("a")
        mount.symlink_to(volume)
        c = self._make(str(mount))
        c.poll()
        scandir = os.scandir
        with tempfile.TemporaryDirectory(dir="/dev/shm") as other:

            def lose_the_volume(path):
                mount.unlink()
                mount.symlink_to(other)
                return scandir(path)

            monkeypatch.setattr(os, "scandir", lose_the_volume)
            with pytest.raises(OSError, match="during the scan"):
                c.poll()
            monkeypatch.undo()
            mount.unlink()
        mount.symlink_to(volume)
        assert c.poll() == []

    def test_a_file_that_vanishes_during_the_scan_does_not_hide_the_others(self, tmp_path):
        (tmp_path / "a.txt").write_text("a")
        (tmp_path / "gone.txt").symlink_to(tmp_path / "nowhere")
        assert [e.source.filename for e in self._make(str(tmp_path)).poll()] == ["a.txt"]

    def test_a_flat_scan_leaves_subfolders_out(self, tmp_path):
        (tmp_path / "a.txt").write_text("a")
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "b.txt").write_text("b")
        found = {
            recursive: sorted(
                e.source.filename for e in LocalFolderConnector(
                    {"path": str(tmp_path), "recursive": recursive}).poll()
            )
            for recursive in (True, False)
        }
        assert found == {True: ["a.txt", "b.txt"], False: ["a.txt"]}

    def test_first_poll_finds_supported_file(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_text("hello")
        with patch("src.connectors.local_folder.app_config") as mock_cfg:
            mock_cfg.SUPPORTED_EXTENSIONS = [".txt"]
            mock_cfg.CONNECTOR_LOCAL_ROOTS = [str(tmp_path)]
            c = self._make(str(tmp_path))
            sources = [e.source for e in c.poll()]
        assert len(sources) == 1
        assert sources[0].filename == "doc.txt"

    def test_poll_detects_added_file(self, tmp_path):
        with patch("src.connectors.local_folder.app_config") as mock_cfg:
            mock_cfg.SUPPORTED_EXTENSIONS = [".txt"]
            mock_cfg.CONNECTOR_LOCAL_ROOTS = [str(tmp_path)]
            c = self._make(str(tmp_path))
            # Initial poll — no files yet
            events = c.poll()
            assert events == []
            # Add a file
            (tmp_path / "new.txt").write_text("content")
            events = c.poll()
        assert len(events) == 1
        assert events[0].event_type == EventType.ADDED
        assert events[0].source.filename == "new.txt"

    def test_poll_detects_modified_file(self, tmp_path):
        f = tmp_path / "file.txt"
        f.write_text("v1")
        with patch("src.connectors.local_folder.app_config") as mock_cfg:
            mock_cfg.SUPPORTED_EXTENSIONS = [".txt"]
            mock_cfg.CONNECTOR_LOCAL_ROOTS = [str(tmp_path)]
            c = self._make(str(tmp_path))
            c.poll()  # establish baseline
            # Modify mtime
            os.utime(f, (time.time() + 1, time.time() + 1))
            events = c.poll()
        assert any(e.event_type == EventType.MODIFIED for e in events)

    def test_poll_detects_deleted_file(self, tmp_path):
        f = tmp_path / "gone.txt"
        f.write_text("data")
        with patch("src.connectors.local_folder.app_config") as mock_cfg:
            mock_cfg.SUPPORTED_EXTENSIONS = [".txt"]
            mock_cfg.CONNECTOR_LOCAL_ROOTS = [str(tmp_path)]
            c = self._make(str(tmp_path))
            c.poll()  # establish baseline
            f.unlink()
            events = c.poll()
        assert any(e.event_type == EventType.DELETED for e in events)

    def test_poll_no_changes_returns_empty(self, tmp_path):
        (tmp_path / "stable.txt").write_text("data")
        with patch("src.connectors.local_folder.app_config") as mock_cfg:
            mock_cfg.SUPPORTED_EXTENSIONS = [".txt"]
            mock_cfg.CONNECTOR_LOCAL_ROOTS = [str(tmp_path)]
            c = self._make(str(tmp_path))
            c.poll()
            events = c.poll()
        assert events == []

    def test_extension_filter(self, tmp_path):
        (tmp_path / "keep.txt").write_text("yes")
        (tmp_path / "skip.pdf").write_bytes(b"%PDF")
        c = self._make(str(tmp_path), extensions=[".txt"])
        sources = [e.source for e in c.poll()]
        filenames = [s.filename for s in sources]
        assert "keep.txt" in filenames
        assert "skip.pdf" not in filenames

    def test_fetch_returns_bytes(self, tmp_path):
        f = tmp_path / "data.txt"
        f.write_bytes(b"hello bytes")
        c = self._make(str(tmp_path))
        source = DocumentSource(source_id=str(f), filename="data.txt")
        assert c.fetch(source) == b"hello bytes"

    def test_non_recursive_does_not_descend(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "deep.txt").write_text("deep")
        (tmp_path / "top.txt").write_text("top")
        with patch("src.connectors.local_folder.app_config") as mock_cfg:
            mock_cfg.SUPPORTED_EXTENSIONS = [".txt"]
            mock_cfg.CONNECTOR_LOCAL_ROOTS = [str(tmp_path)]
            c = self._make(str(tmp_path), recursive=False)
            sources = [e.source for e in c.poll()]
        filenames = [s.filename for s in sources]
        assert "top.txt" in filenames
        assert "deep.txt" not in filenames


# ---------------------------------------------------------------------------
# WebhookConnector
# ---------------------------------------------------------------------------

class TestWebhookConnector:

    def _make(self, secret=None):
        cfg = {}
        if secret:
            cfg["secret"] = secret
        return WebhookConnector(cfg)

    def test_connector_type(self):
        assert self._make().connector_type == "webhook"

    def test_poll_empty(self):
        c = self._make()
        assert list(c.poll()) == []

    def test_push_event_valid_added(self):
        c = self._make()
        errors = c.push_event({
            "event_type": "added",
            "source_id": "doc-123",
            "filename": "report.pdf",
            "fetch_url": "https://example.com/report.pdf",
        })
        assert errors == []
        events = list(c.poll())
        assert len(events) == 1
        assert events[0].event_type == EventType.ADDED
        assert events[0].source.filename == "report.pdf"

    def test_push_event_valid_deleted(self):
        c = self._make()
        errors = c.push_event({
            "event_type": "deleted",
            "source_id": "doc-456",
        })
        assert errors == []
        events = list(c.poll())
        assert events[0].event_type == EventType.DELETED

    def test_push_event_missing_source_id(self):
        c = self._make()
        errors = c.push_event({"event_type": "added", "fetch_url": "https://x.com"})
        assert any("source_id" in e for e in errors)

    def test_push_event_missing_fetch_url_for_added(self):
        c = self._make()
        errors = c.push_event({"event_type": "added", "source_id": "x"})
        assert any("fetch_url" in e for e in errors)

    def test_push_event_bad_event_type(self):
        c = self._make()
        errors = c.push_event({"event_type": "upsert", "source_id": "x"})
        assert errors

    def test_poll_drains_queue(self):
        c = self._make()
        for i in range(3):
            c.push_event({
                "event_type": "added",
                "source_id": f"doc-{i}",
                "fetch_url": "https://x.com",
            })
        events = list(c.poll())
        assert len(events) == 3
        assert list(c.poll()) == []  # drained

    def test_fetch_goes_through_safe_fetch(self):
        """It used to call urlopen directly, past a hostname-string check (audit M4)."""
        from src.utils.safe_fetch import FetchResult

        c = self._make()
        source = DocumentSource(
            source_id="doc-1", filename="f.txt",
            metadata={"fetch_url": "https://example.com/f.txt"},
        )
        fetched = FetchResult(
            url="https://example.com/f.txt",
            status_code=200,
            content_type="application/pdf",
            content=b"%PDF-1.7\n\x93\xff\x00",
        )
        with patch("src.connectors.webhook.safe_fetch", return_value=fetched) as safe:
            data = c.fetch(source)

        assert data == b"%PDF-1.7\n\x93\xff\x00"  # byte for byte, never decoded
        # https only: a webhook fetch over plain HTTP is a document in clear text.
        assert safe.call_args.kwargs["require_https"] is True
        assert safe.call_args.kwargs["max_bytes"] > 0

    def test_fetch_refuses_an_error_page(self):
        from src.utils.safe_fetch import FetchResult

        source = DocumentSource(
            source_id="doc-1", filename="f.txt",
            metadata={"fetch_url": "https://example.com/f.txt"},
        )
        fetched = FetchResult(
            url="https://example.com/f.txt", status_code=404,
            content_type="text/html", content=b"Not found",
        )
        connector = self._make()
        with patch("src.connectors.webhook.safe_fetch", return_value=fetched):
            with pytest.raises(ValueError, match="404"):
                connector.fetch(source)

    def test_fetch_raises_if_no_url(self):
        c = self._make()
        source = DocumentSource(source_id="x", filename="x.txt")
        with pytest.raises(ValueError, match="fetch_url"):
            c.fetch(source)


# ---------------------------------------------------------------------------
# ConnectorRegistry
# ---------------------------------------------------------------------------

class TestConnectorRegistry:

    def test_available_types(self):
        reg = ConnectorRegistry()
        types = reg.available_types()
        assert "local_folder" in types
        assert "webhook" in types
        # s3 was removed (audit M5, decision D5): it could not run in the shipped
        # image at all, and it accepted an owner-supplied endpoint_url while falling
        # back to the server's own AWS credentials.
        assert "s3" not in types

    def test_get_class_known(self):
        reg = ConnectorRegistry()
        cls = reg.get_class("local_folder")
        assert cls is LocalFolderConnector

    def test_get_class_unknown(self):
        reg = ConnectorRegistry()
        assert reg.get_class("nonexistent") is None

    def test_add_and_get(self, tmp_path):
        reg = ConnectorRegistry()
        inst = reg.add("id-1", "local_folder", {"path": str(tmp_path)})
        assert inst is reg.get("id-1")
        assert inst.connector_id == "id-1"

    def test_add_unknown_type_raises(self):
        reg = ConnectorRegistry()
        with pytest.raises(ValueError, match="Unknown connector type"):
            reg.add("id-2", "ftp", {})

    def test_remove(self, tmp_path):
        reg = ConnectorRegistry()
        reg.add("id-3", "local_folder", {"path": str(tmp_path)})
        reg.remove("id-3")
        assert reg.get("id-3") is None

    def test_all_instances(self, tmp_path):
        reg = ConnectorRegistry()
        reg.add("a", "local_folder", {"path": str(tmp_path)})
        reg.add("b", "webhook", {})
        assert len(reg.all_instances()) == 2

    def test_load_from_db_skips_unknown_type(self):
        reg = ConnectorRegistry()
        mock_db = MagicMock()
        mock_db.is_connected = True
        mock_db.connectors.list_all.return_value = [
            {"id": "x", "connector_type": "ftp", "config": {}, "workspace_id": None},
        ]
        reg.load_from_db(mock_db)
        assert reg.get("x") is None

    def test_load_from_db_loads_known_type(self, tmp_path):
        reg = ConnectorRegistry()
        mock_db = MagicMock()
        mock_db.is_connected = True
        mock_db.connectors.list_all.return_value = [
            {
                "id": "folder-1",
                "connector_type": "local_folder",
                "config": {"path": str(tmp_path)},
                "workspace_id": None,
            },
        ]
        reg.load_from_db(mock_db)
        assert reg.get("folder-1") is not None


# ---------------------------------------------------------------------------
# SyncWorker
# ---------------------------------------------------------------------------

class TestSyncWorker:

    def _make_worker(self, registry=None, db=None, processor=None):
        return SyncWorker(
            registry or MagicMock(),
            db or MagicMock(),
            processor or MagicMock(),
        )

    def test_start_stop(self):
        w = self._make_worker()
        w.start()
        assert w._thread is not None
        assert w._thread.is_alive()
        w.stop()
        assert not w._thread.is_alive()

    def test_start_is_idempotent(self):
        w = self._make_worker()
        w.start()
        t1 = w._thread
        w.start()
        assert w._thread is t1
        w.stop()

    def test_is_due_returns_true_initially(self):
        w = self._make_worker()
        connector = MagicMock()
        connector.connector_id = "c1"
        w._db.connectors.interval.return_value = 900
        assert w._is_due(connector) is True

    def test_is_due_false_after_recent_run(self):
        w = self._make_worker()
        connector = MagicMock()
        connector.connector_id = "c1"
        w._db.connectors.interval.return_value = 900
        w._next_run["c1"] = time.monotonic() + 900
        assert w._is_due(connector) is False

    def test_a_failed_creator_check_syncs_nothing_and_keeps_the_connector(self):
        w = self._make_worker()
        w._db.connectors.interval.return_value = 900
        w._db.connectors.remove_abandoned.side_effect = RuntimeError("database gone")
        connector = MagicMock(connector_id="c-1")
        with pytest.raises(RuntimeError, match="database gone"):
            w._sync_one(connector)
        connector.poll.assert_not_called()
        w._registry.remove.assert_not_called()

    def test_an_interval_of_zero_does_not_sync_on_every_tick(self):
        w = self._make_worker()
        w._db.connectors.remove_abandoned.return_value = []
        w._db.connectors.interval.return_value = 0
        connector = MagicMock(connector_id="c-1")
        connector.poll.return_value = []
        connector.has_pending.return_value = False
        w._sync_one(connector)
        assert (connector.poll.call_count, w._is_due(connector)) == (1, False)

    def test_one_failing_sync_does_not_end_the_worker(self):
        broken, healthy = MagicMock(connector_id="broken"), MagicMock(connector_id="healthy")
        w = self._make_worker()
        w._registry.all_instances.return_value = [broken, healthy]
        synced = []

        def sync(connector):
            synced.append(connector.connector_id)
            if connector is broken:
                raise RuntimeError("foreign key violation")
            w._stop_event.set()

        w._sync_one = sync
        w._loop()
        assert synced == ["broken", "healthy"]

    def test_a_connector_the_database_no_longer_has_is_not_synced(self):
        w = self._make_worker()
        w._db.connectors.interval.return_value = None
        w._db.connectors.remove_abandoned.return_value = []
        connector = MagicMock(connector_id="c-1")
        w._sync_one(connector)
        connector.poll.assert_not_called()

    def test_handle_delete_is_bound_to_the_connector_its_workspace_and_its_owner(self):
        mock_db = MagicMock()
        mock_db.connectors.retire_document.return_value = True
        w = self._make_worker(db=mock_db)
        connector = MagicMock(connector_id="c-1", workspace_id="ws-a", owner_user_id="u-1")
        source = DocumentSource(source_id="/path/file.txt", filename="file.txt")
        w._handle_delete(connector, source)
        mock_db.connectors.retire_document.assert_called_once_with(
            hashlib.sha256(b"/path/file.txt").hexdigest(), "file.txt",
            source_id="c-1", deleted_by="u-1", scope="ws-a",
        )

    def test_handle_delete_retires_nothing_for_a_connector_without_a_workspace(self):
        mock_db = MagicMock()
        w = self._make_worker(db=mock_db)
        connector = MagicMock(connector_id="c-1", workspace_id=None, owner_user_id="u-1")
        w._handle_delete(connector, DocumentSource(source_id="f", filename="file.txt"))
        mock_db.connectors.retire_document.assert_not_called()

    def test_handle_event_added_calls_ingest(self, tmp_path):
        mock_processor = MagicMock()
        mock_processor.ingest_document.return_value = (True, "ok", 1)
        w = self._make_worker(processor=mock_processor)
        connector = MagicMock()
        connector.workspace_id = None
        connector.fetch.return_value = b"pdf content"
        source = DocumentSource(source_id="doc.pdf", filename="doc.pdf")
        event = DocumentEvent(EventType.ADDED, source)
        w._handle_event(connector, event, {"added": 0, "updated": 0, "deleted": 0})
        mock_processor.ingest_document.assert_called_once()

    def test_handle_event_oversized_file_skipped(self):
        mock_processor = MagicMock()
        w = self._make_worker(processor=mock_processor)
        connector = MagicMock()
        from src.connectors.base import MAX_FILE_BYTES
        connector.fetch.return_value = b"x" * (MAX_FILE_BYTES + 1)
        source = DocumentSource(source_id="huge.pdf", filename="huge.pdf")
        event = DocumentEvent(EventType.ADDED, source)
        w._handle_event(connector, event, {"added": 0, "updated": 0, "deleted": 0})
        mock_processor.ingest_document.assert_not_called()

    def test_handle_event_fetch_failure_does_not_raise(self):
        mock_processor = MagicMock()
        w = self._make_worker(processor=mock_processor)
        connector = MagicMock()
        connector.fetch.side_effect = OSError("network error")
        source = DocumentSource(source_id="x.pdf", filename="x.pdf")
        event = DocumentEvent(EventType.ADDED, source)
        # Should not raise
        w._handle_event(connector, event, {"added": 0, "updated": 0, "deleted": 0})
        mock_processor.ingest_document.assert_not_called()


class TestManualSync:

    def test_a_requested_sync_is_due_at_once_and_only_once(self):
        w = SyncWorker(MagicMock(), MagicMock(), MagicMock())
        w._db.connectors.remove_abandoned.return_value = []
        w._db.connectors.interval.return_value = 900
        connector = MagicMock(connector_id="c-1")
        connector.poll.return_value = []
        connector.has_pending.return_value = False
        w._sync_one(connector)
        w.request_sync("c-1")
        due = w._is_due(connector)
        w._sync_one(connector)
        assert (due, w._is_due(connector)) == (True, False)

    def test_a_connector_with_events_left_over_is_due_again_at_once(self):
        w = SyncWorker(MagicMock(), MagicMock(), MagicMock())
        w._db.connectors.remove_abandoned.return_value = []
        w._db.connectors.interval.return_value = 900
        connector = MagicMock(connector_id="c-1")
        connector.poll.return_value = []
        connector.has_pending.return_value = True
        w._sync_one(connector)
        assert w._is_due(connector) is True
