"""One document, one delivery or one request cannot take an unbounded share of the process."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest

from src import config
from src.connectors.base import DocumentSource
from src.connectors.local_folder import LocalFolderConnector
from src.connectors.webhook import WebhookConnector
from src.rag.doc_type import CannotIngest, load_chunks
from src.rag.loaders import Loader
from src.utils import safe_fetch as sf

pytestmark = pytest.mark.unit


def test_a_document_with_more_chunks_than_the_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_DOCUMENT_CHUNKS", 3)
    path = tmp_path / "long.txt"
    path.write_text("word " * 2000, encoding="utf-8")
    with pytest.raises(CannotIngest, match="too long"):
        load_chunks(str(path))


def test_a_pdf_is_dropped_as_soon_as_its_text_passes_the_limit(tmp_path, monkeypatch):
    from reportlab.pdfgen import canvas

    path = tmp_path / "pages.pdf"
    pdf = canvas.Canvas(str(path))
    for _ in range(5):
        pdf.drawString(72, 700, "x" * 80)
        pdf.showPage()
    pdf.save()
    monkeypatch.setattr(config, "MAX_DOCUMENT_CHUNKS", 1)
    monkeypatch.setattr(config, "CHUNK_SIZE", 100)
    ok, message = Loader().load_pdf_pages(str(path))
    assert (ok, "too long" in message) == (False, True)


def test_a_folder_file_is_read_no_further_than_the_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONNECTOR_LOCAL_ROOTS", [str(tmp_path)])
    monkeypatch.setattr("src.connectors.local_folder.MAX_FILE_BYTES", 100)
    path = tmp_path / "big.txt"
    path.write_bytes(b"x" * 1000)
    connector = LocalFolderConnector({"path": str(tmp_path)})
    assert len(connector.fetch(DocumentSource(str(path), "big.txt"))) == 101


def _deletion(number: int) -> dict[str, str]:
    return {"event_type": "deleted", "source_id": str(number)}


def test_a_full_webhook_queue_takes_no_more(monkeypatch):
    monkeypatch.setattr("src.connectors.webhook._MAX_QUEUED", 2)
    connector = WebhookConnector({})
    connector.push_event(_deletion(1))
    connector.push_event(_deletion(2))
    with pytest.raises(__import__("queue").Full):
        connector.push_event(_deletion(3))


def test_a_queued_event_keeps_nothing_the_connector_does_not_use():
    connector = WebhookConnector({})
    connector.push_event({**_deletion(1), "metadata": {"note": "x" * 1000}})
    assert connector.poll()[0].source.metadata == {"fetch_url": ""}


class _Trickle(BaseHTTPRequestHandler):
    """Sends a byte often enough that no single read times out."""

    def do_GET(self) -> None:  # noqa: N802 — the name http.server calls
        self.send_response(200)
        self.send_header("Content-Length", "1000000")
        self.end_headers()
        try:
            for _ in range(40):
                self.wfile.write(b"x")
                time.sleep(0.1)
        except OSError:
            pass
        self.close_connection = True

    def log_message(self, *args: object) -> None:
        pass


def test_a_response_that_trickles_is_given_up_at_the_deadline(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Trickle)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(sf, "resolve_and_validate", MagicMock())  # loopback is refused
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(sf, "_DEADLINE", 0.5)
    started = time.monotonic()
    try:
        with pytest.raises(Exception):  # noqa: B017, PT011 — how the cut shows depends on the framing
            sf.safe_fetch(f"http://127.0.0.1:{server.server_port}/", timeout=2)
    finally:
        server.shutdown()
    assert time.monotonic() - started < 3
