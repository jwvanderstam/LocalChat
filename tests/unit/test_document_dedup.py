"""
Document Re-ingestion Dedup Tests
==================================

Unit tests for duplicate detection via SHA-256 file hash.

Scenarios tested:
- New document (no prior record) → ingested normally
- Same filename + same hash → skipped, existing doc_id returned
- Same filename + different hash → existing document updated in place
  (same doc_id preserved — citations that reference it stay valid);
  old chunks retired, new chunks inserted
- workspace_id is threaded through to document_exists (dedup is per-workspace)
- _compute_file_hash produces consistent SHA-256 hex digest
"""

import hashlib
from unittest.mock import MagicMock, call, patch  # noqa: F401

import pytest

from src.rag.doc_type import DocType, LoadedDocument
from src.rag.processor import _compute_file_hash

# ---------------------------------------------------------------------------
# _compute_file_hash
# ---------------------------------------------------------------------------

class TestComputeFileHash:
    def test_returns_sha256_hex(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_bytes(b"hello world")
        result = _compute_file_hash(str(f))
        expected = hashlib.sha256(b"hello world").hexdigest()
        assert result == expected

    def test_different_content_gives_different_hash(self, tmp_path):
        a = tmp_path / "a.txt"
        b = tmp_path / "b.txt"
        a.write_bytes(b"content A")
        b.write_bytes(b"content B")
        assert _compute_file_hash(str(a)) != _compute_file_hash(str(b))

    def test_same_content_gives_same_hash(self, tmp_path):
        a = tmp_path / "a.txt"
        b = tmp_path / "b.txt"
        a.write_bytes(b"identical")
        b.write_bytes(b"identical")
        assert _compute_file_hash(str(a)) == _compute_file_hash(str(b))

    def test_large_file_processed_in_blocks(self, tmp_path):
        """Verify files larger than the 64 KiB block still hash correctly."""
        data = b"x" * (200 * 1024)  # 200 KiB
        f = tmp_path / "large.bin"
        f.write_bytes(data)
        result = _compute_file_hash(str(f))
        assert result == hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# ingest_document dedup logic
# ---------------------------------------------------------------------------

@pytest.fixture
def processor():
    """Return a DocumentProcessor with all heavy dependencies mocked."""
    from unittest.mock import MagicMock

    from src.rag.processor import DocumentProcessor

    return DocumentProcessor(db=MagicMock(), ollama_client=MagicMock())


@pytest.fixture
def txt_file(tmp_path):
    f = tmp_path / "report.txt"
    f.write_text("Some document content for testing.", encoding="utf-8")
    return str(f)


FILE_HASH = hashlib.sha256(b"Some document content for testing.").hexdigest()


class TestIngestDocumentDedup:
    """DocumentProcessor with injected mocks — no real services needed."""

    def test_new_document_is_ingested(self, processor, txt_file):
        mock_db = processor._db
        mock_ollama = processor._ollama_client
        mock_db.documents.exists.return_value = (False, {})
        mock_db.documents.insert.return_value = 42
        mock_ollama.get_embedding_model.return_value = "nomic-embed-text"

        with (
            patch("src.rag.processor._compute_file_hash", return_value=FILE_HASH),
            patch("src.rag.processor.load_chunks",
                  return_value=LoadedDocument([{"text": "chunk", "metadata": {}}], "content", DocType.TXT, "text-v1")),
            patch.object(processor, "_build_embeddings_batch",
                         return_value=([{"chunk_text": "chunk"}], 0)),
        ):
            success, msg, doc_id = processor.ingest_document(txt_file)

        assert success is True
        assert doc_id == 42
        mock_db.documents.exists.assert_called_once_with("report.txt", None)
        mock_db.documents.retire_chunks.assert_not_called()
        mock_db.documents.update.assert_not_called()
        mock_db.documents.insert.assert_called_once()
        _, kwargs = mock_db.documents.insert.call_args
        assert kwargs.get("content_hash") == FILE_HASH

    def test_new_document_passes_workspace_id_to_document_exists(self, processor, txt_file):
        """Dedup must be scoped per-workspace, not global by filename alone."""
        mock_db = processor._db
        mock_ollama = processor._ollama_client
        mock_db.documents.exists.return_value = (False, {})
        mock_db.documents.insert.return_value = 42
        mock_ollama.get_embedding_model.return_value = "nomic-embed-text"

        with (
            patch("src.rag.processor._compute_file_hash", return_value=FILE_HASH),
            patch("src.rag.processor.load_chunks",
                  return_value=LoadedDocument([{"text": "chunk", "metadata": {}}], "content", DocType.TXT, "text-v1")),
            patch.object(processor, "_build_embeddings_batch",
                         return_value=([{"chunk_text": "chunk"}], 0)),
        ):
            processor.ingest_document(txt_file, workspace_id="ws-1")

        mock_db.documents.exists.assert_called_once_with("report.txt", "ws-1")

    def test_same_hash_skips_ingestion(self, processor, txt_file):
        mock_db = processor._db
        mock_db.documents.exists.return_value = (
            True,
            {"id": 7, "chunk_count": 5, "content_hash": FILE_HASH},
        )

        with patch("src.rag.processor._compute_file_hash", return_value=FILE_HASH):
            success, msg, doc_id = processor.ingest_document(txt_file)

        assert success is True
        assert doc_id == 7
        assert "up to date" in msg
        mock_db.documents.retire_chunks.assert_not_called()
        mock_db.documents.update.assert_not_called()
        mock_db.documents.insert.assert_not_called()

    def test_different_hash_updates_document_in_place(self, processor, txt_file):
        """Replacing changed content must preserve the document id (UPDATE,
        not soft-delete + insert-new) — citations referencing this id must
        stay valid, and no tombstone row should accumulate."""
        old_hash = "a" * 64
        mock_db = processor._db
        mock_ollama = processor._ollama_client
        mock_db.documents.exists.return_value = (
            True,
            {"id": 3, "chunk_count": 10, "content_hash": old_hash},
        )
        mock_ollama.get_embedding_model.return_value = "nomic-embed-text"

        with (
            patch("src.rag.processor._compute_file_hash", return_value=FILE_HASH),
            patch("src.rag.processor.load_chunks",
                  return_value=LoadedDocument([{"text": "chunk", "metadata": {}}], "content", DocType.TXT, "text-v1")),
            patch.object(processor, "_build_embeddings_batch",
                         return_value=([{"chunk_text": "chunk"}], 0)),
        ):
            success, msg, doc_id = processor.ingest_document(txt_file)

        assert success is True
        assert doc_id == 3
        mock_db.documents.retire.assert_not_called()
        mock_db.documents.insert.assert_not_called()
        mock_db.documents.retire_chunks.assert_called_once()
        args, kwargs = mock_db.documents.retire_chunks.call_args
        assert args[0] == 3
        assert "conn" in kwargs
        mock_db.documents.update.assert_called_once()
        args, kwargs = mock_db.documents.update.call_args
        assert args[0] == 3
        assert kwargs.get("content_hash") == FILE_HASH
        assert "conn" in kwargs

    def test_same_hash_but_zero_chunks_updates_document_in_place(self, processor, txt_file):
        """A prior ingestion that died between the document write and
        insert_chunks_batch() leaves chunk_count=0 with a matching hash —
        this must not be reported as 'up to date' forever."""
        mock_db = processor._db
        mock_ollama = processor._ollama_client
        mock_db.documents.exists.return_value = (
            True,
            {"id": 5, "chunk_count": 0, "content_hash": FILE_HASH},
        )
        mock_ollama.get_embedding_model.return_value = "nomic-embed-text"

        with (
            patch("src.rag.processor._compute_file_hash", return_value=FILE_HASH),
            patch("src.rag.processor.load_chunks",
                  return_value=LoadedDocument([{"text": "chunk", "metadata": {}}], "content", DocType.TXT, "text-v1")),
            patch.object(processor, "_build_embeddings_batch",
                         return_value=([{"chunk_text": "chunk"}], 0)),
        ):
            success, msg, doc_id = processor.ingest_document(txt_file)

        assert success is True
        assert doc_id == 5
        mock_db.documents.insert.assert_not_called()
        mock_db.documents.retire_chunks.assert_called_once()
        mock_db.documents.update.assert_called_once()
        args, _ = mock_db.documents.update.call_args
        assert args[0] == 5

    def test_chunks_data_tagged_with_replace_doc_id_before_insert(self, processor, txt_file):
        """Each chunk dict must carry the real (replaced) doc_id when insert_chunks_batch runs."""
        old_hash = "a" * 64
        mock_db = processor._db
        mock_ollama = processor._ollama_client
        mock_db.documents.exists.return_value = (
            True, {"id": 3, "chunk_count": 10, "content_hash": old_hash}
        )
        mock_ollama.get_embedding_model.return_value = "nomic-embed-text"

        with (
            patch("src.rag.processor._compute_file_hash", return_value=FILE_HASH),
            patch("src.rag.processor.load_chunks",
                  return_value=LoadedDocument([{"text": "chunk", "metadata": {}}], "content", DocType.TXT, "text-v1")),
            patch.object(processor, "_build_embeddings_batch",
                         return_value=([{"chunk_text": "chunk", "doc_id": 0}], 0)),
        ):
            processor.ingest_document(txt_file)

        mock_db.documents.insert_chunks.assert_called_once()
        (chunks_data,), kwargs = mock_db.documents.insert_chunks.call_args
        assert chunks_data[0]["doc_id"] == 3
        assert "conn" in kwargs

    def test_replace_progress_callback_called(self, processor, txt_file):
        old_hash = "b" * 64
        progress_calls = []
        mock_db = processor._db
        mock_ollama = processor._ollama_client
        mock_db.documents.exists.return_value = (
            True, {"id": 1, "chunk_count": 2, "content_hash": old_hash}
        )
        mock_ollama.get_embedding_model.return_value = "nomic-embed-text"

        with (
            patch("src.rag.processor._compute_file_hash", return_value=FILE_HASH),
            patch("src.rag.processor.load_chunks",
                  return_value=LoadedDocument([{"text": "c", "metadata": {}}], "c", DocType.TXT, "text-v1")),
            patch.object(processor, "_build_embeddings_batch",
                         return_value=([{"chunk_text": "c"}], 0)),
        ):
            processor.ingest_document(txt_file, progress_callback=progress_calls.append)

        assert any("Replacing" in m for m in progress_calls)


class TestAConnectorAndAnUpload:

    def test_a_connector_does_not_replace_a_document_a_user_uploaded(self, processor, txt_file):
        """The name was free when the connector picked it, and an upload took it since."""
        processor._db.documents.exists.return_value = (
            True, {"id": 7, "chunk_count": 1, "content_hash": "other", "source_id": None})

        success, message, doc_id = processor.ingest_document(txt_file, workspace_id="ws-1", source_id="c-1")

        assert (success, doc_id) == (False, None)
        assert "uploaded by a user" in message
        processor._db.documents.retire_chunks.assert_not_called()

    def test_an_upload_that_arrived_while_the_connector_was_reading_is_kept(self, processor, txt_file):
        processor._db.documents.exists.return_value = (
            True, {"id": 7, "chunk_count": 1, "content_hash": "other", "source_id": "c-1"})
        processor._db.documents.update.return_value = False
        processor._ollama_client.get_embedding_model.return_value = "embed"
        with patch.object(processor, "_build_embeddings_batch", return_value=([{"chunk_text": "a"}], 0)):
            success, message, _ = processor.ingest_document(txt_file, workspace_id="ws-1", source_id="c-1")

        assert (success, "while it was being read" in message) == (False, True)
        processor._db.documents.insert_chunks.assert_not_called()
