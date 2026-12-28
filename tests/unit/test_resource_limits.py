"""One document, one delivery or one request cannot take an unbounded share of the process."""

from __future__ import annotations

import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest

from src import config
from src.connectors.base import DocumentSource
from src.connectors.local_folder import LocalFolderConnector
from src.connectors.webhook import WebhookConnector
from src.rag import doc_type
from src.rag.chunking import Chunker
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


def test_only_one_document_is_read_at_a_time(monkeypatch):
    reading: list[str] = []
    most = []

    def read(file_path: str, progress: object) -> None:
        reading.append(file_path)
        most.append(len(reading))
        time.sleep(0.05)
        reading.remove(file_path)

    monkeypatch.setattr("src.rag.doc_type._load", read)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(load_chunks, ["a.docx", "b.pdf", "c.py"]))
    assert most == [1, 1, 1]


def test_an_image_does_not_wait_for_a_document_being_read(monkeypatch):
    monkeypatch.setattr("src.rag.doc_type._load", lambda file_path, progress: file_path)
    with doc_type._READING, ThreadPoolExecutor(1) as pool:
        assert pool.submit(load_chunks, "scan.png").result(timeout=2) == "scan.png"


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
    one_too_many = _deletion(3)
    with pytest.raises(queue.Full):
        connector.push_event(one_too_many)


def test_a_turn_takes_no_new_event_after_its_time_and_keeps_the_rest(monkeypatch):
    monkeypatch.setattr("src.connectors.webhook._TURN_SECONDS", 0)
    connector = WebhookConnector({})
    connector.push_event(_deletion(1))
    connector.push_event(_deletion(2))
    taken = [event.source.source_id for event in connector.poll()]
    assert (taken, connector.has_pending()) == (["1"], True)


def test_a_pdf_that_takes_too_long_to_read_is_dropped(tmp_path, monkeypatch):
    from reportlab.pdfgen import canvas

    path = tmp_path / "slow.pdf"
    pdf = canvas.Canvas(str(path))
    pdf.drawString(72, 700, "one page")
    pdf.save()
    monkeypatch.setattr("src.rag.loaders._PDF_SECONDS", -1)
    ok, message = Loader().load_pdf_pages(str(path))
    assert (ok, "took longer" in message) == (False, True)


def test_a_large_python_file_is_split_without_being_parsed(monkeypatch):
    monkeypatch.setattr("src.rag.chunking._MAX_PARSED_CODE", 10)
    monkeypatch.setattr("ast.parse", MagicMock(side_effect=AssertionError("parsed")))
    assert Chunker().chunk_code_python("def first():\n    return 1\n")[0]["section_title"] is None


def test_a_heading_in_a_word_file_keeps_its_mark(tmp_path):
    from docx import Document

    document = Document()
    document.add_heading("Notice", level=2)
    document.add_paragraph("Ninety days apply.")
    document.save(str(tmp_path / "a.docx"))
    assert Loader().load_docx_file(str(tmp_path / "a.docx")) == (True, "## Notice\nNinety days apply.")


def test_a_queued_event_keeps_nothing_the_connector_does_not_use():
    connector = WebhookConnector({})
    connector.push_event({**_deletion(1), "metadata": {"note": "x" * 1000}})
    assert next(iter(connector.poll())).source.metadata == {"fetch_url": ""}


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
