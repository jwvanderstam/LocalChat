"""
Document Processor
==================

Ingests documents (load, chunk, embed, store) and hands questions to the Retriever.
"""

import hashlib
import os
from typing import Any

from .. import config

# Both read via globals() in __init__ so tests can patch src.rag.processor.db and
# .ollama_client; ruff cannot see that access, hence the noqa.
from ..db import Database, db  # noqa: F401
from ..hooks import hook_bus
from ..monitoring import counted, timed
from ..ollama_client import OllamaClient, ollama_client  # noqa: F401
from ..performance.batch_processor import BatchEmbeddingProcessor
from ..utils.logging_config import get_logger
from ..utils.scope import ALL_WORKSPACES, Scope
from .doc_type import CannotIngest, LoadedDocument, Progress, load_chunks
from .injection_flags import scan as scan_for_injection
from .loaders import _detect_language
from .retrieval import KnowledgeScope, RetrievalResult, Retriever

logger = get_logger(__name__)

_NO_EMBEDDING_MODEL = (
    "Welcome to LocalChat! Enjoy your stay. "
    "Documents need an embedding model that is not installed yet — please download "
    f"{config.OLLAMA_EMBEDDING_MODEL} in the Models section to start."
)


def _document_metadata(
    filename: str, file_path: str, chunks: list[dict[str, Any]], stored: int
) -> dict[str, Any]:
    """The document row's metadata, with the injection flags its chunks raise."""
    metadata: dict[str, Any] = {'total_chunks': stored, 'file_path': file_path}
    # The chunks are exactly what retrieval can put in front of the model.
    # Flagged, never refused — the scan is a heuristic, and a document about
    # prompt injection matches it as surely as one carrying an attack.
    injection_flags = scan_for_injection([c['text'] for c in chunks])
    if injection_flags:
        metadata['injection_flags'] = injection_flags
        logger.warning(
            f"[RAG] {filename} carries instruction-shaped text: {', '.join(injection_flags)}"
        )
    return metadata


def _compute_file_hash(file_path: str) -> str:
    """Return the SHA-256 hex digest of a file's raw bytes."""
    h = hashlib.sha256()
    with open(file_path, 'rb') as f:
        for block in iter(lambda: f.read(65536), b''):
            h.update(block)
    return h.hexdigest()


class DocumentProcessor:
    """Takes documents in, and answers what they say about a question."""

    def __init__(
        self,
        db: Database | None = None,
        ollama_client: OllamaClient | None = None,
    ) -> None:
        # globals() reads the module-level names so patches on src.rag.processor.db
        # and .ollama_client are respected when creating instances inside tests.
        _g = globals()
        self._db: Database = db if db is not None else _g['db']
        self._ollama_client: OllamaClient = ollama_client if ollama_client is not None else _g['ollama_client']
        self.retriever = Retriever(self._db, self._ollama_client)
        logger.info("DocumentProcessor initialized")

    def retrieve_context(
        self,
        query: str,
        top_k: int | None = None,
        use_hybrid_search: bool = True,
        filename_filter: list[str] | None = None,
        additional_workspace_ids: list[str] | None = None,
        source_ids: list[str] | None = None,
        *,
        scope: Scope,
        knowledge_scope: KnowledgeScope = "local",
    ) -> list[RetrievalResult]:
        return self.retriever.retrieve_context(
            query, top_k, use_hybrid_search, filename_filter, additional_workspace_ids, source_ids,
            scope=scope, knowledge_scope=knowledge_scope,
        )

    def format_context_for_llm(self, results: list[RetrievalResult], max_length: int = 30000) -> str:
        return self.retriever.format_context_for_llm(results, max_length)

    def _build_embeddings_batch(
        self,
        chunks_with_metadata: list[dict[str, Any]],
        embedding_model: str,
        filename: str,
        progress_callback: Progress | None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Generate embeddings via BatchEmbeddingProcessor. Returns (chunks_data, failed)."""
        # self._ollama_client, not the module global, so an injected client is honoured.
        processor = BatchEmbeddingProcessor(self._ollama_client, batch_size=config.BATCH_SIZE)
        embeddings = processor.process_batch([c['text'] for c in chunks_with_metadata], embedding_model)

        chunks_data = []
        failed = 0
        for idx, (chunk_meta, embedding) in enumerate(zip(chunks_with_metadata, embeddings, strict=False)):
            if embedding is None:
                failed += 1
                logger.warning(f"Failed to generate embedding for chunk {idx}")
                continue
            metadata = {k: chunk_meta[k] for k in ('page_number', 'section_title') if chunk_meta.get(k)}
            chunks_data.append({
                'chunk_text': chunk_meta['text'], 'chunk_index': chunk_meta['chunk_index'],
                'embedding': embedding, 'metadata': metadata,
            })
            if progress_callback and (idx + 1) % 10 == 0:
                pct = (idx + 1) / len(chunks_with_metadata) * 100
                progress_callback(f"Processing {filename}: {pct:.1f}% ({idx + 1}/{len(chunks_with_metadata)} chunks)")
        return chunks_data, failed

    @timed('rag.ingest_document')
    @counted('rag.document_ingestions')
    def ingest_document(
        self,
        file_path: str,
        progress_callback: Progress | None = None,
        workspace_id: str | None = None,
        source_id: str | None = None,
    ) -> tuple[bool, str, int | None]:
        """Take a document in, or bring the one of the same name up to date.

        Returns (success, message, document id).
        """
        try:
            message, doc_id = self._ingest(file_path, progress_callback, workspace_id, source_id)
        except CannotIngest as e:
            logger.warning(str(e))
            return False, str(e), None
        except Exception as e:
            error_msg = f"Error ingesting document: {e}"
            logger.exception(error_msg)
            return False, error_msg, None
        logger.info(message)
        return True, message, doc_id

    def _ingest(
        self,
        file_path: str,
        progress_callback: Progress | None,
        workspace_id: str | None,
        source_id: str | None,
    ) -> tuple[str, int]:
        report = progress_callback or (lambda _: None)
        filename = os.path.basename(file_path)
        logger.info(f"Starting ingestion for: {filename}")

        file_hash = _compute_file_hash(file_path)
        exists, current = self._db.documents.exists(filename, workspace_id)
        # A connector picks a name nothing holds, but an upload can take it before this runs.
        if exists and source_id and not current.get('source_id'):
            raise CannotIngest(f"'{filename}' was uploaded by a user; a connector does not replace it")
        # A document without chunks is one whose ingest died half-way: its hash matches, and
        # skipping it would leave it empty for good.
        if exists and current.get('content_hash') == file_hash and current.get('chunk_count', 0) > 0:
            message = (
                f"Document '{filename}' is already up to date "
                f"(ID: {current['id']}, {current['chunk_count']} chunks). Skipping ingestion."
            )
            report(message)
            return message, current['id']
        if exists:
            report(f"Replacing existing document '{filename}'...")

        embedding_model = self._ollama_client.get_embedding_model()
        if not embedding_model:
            raise CannotIngest(_NO_EMBEDDING_MODEL)

        document = load_chunks(file_path, progress_callback)
        report(f"Generating embeddings for {len(document.chunks)} chunks...")
        chunks, failed = self._build_embeddings_batch(
            document.chunks, embedding_model, filename, progress_callback
        )
        logger.info(f"Embedded {len(chunks)} chunks with {embedding_model} ({failed} failed)")
        if not chunks:
            raise CannotIngest(f"No chunks were successfully processed for {filename}")

        doc_id = self._store(
            document, chunks, file_path, file_hash,
            replaces=current['id'] if exists else None,
            workspace_id=workspace_id, source_id=source_id,
        )
        # Here and not in SyncWorker: a connector ingests through this method too, so
        # emitting in both would announce one document twice.
        hook_bus.emit("on_document_ingested", {
            "document_id": doc_id,
            "filename": filename,
            "workspace_id": workspace_id,
            "chunks": len(chunks),
            "replaced": exists,
            "source_id": source_id,
        })
        return f"Successfully ingested {filename} ({len(chunks)} chunks)", doc_id

    def _store(
        self,
        document: LoadedDocument,
        chunks: list[dict[str, Any]],
        file_path: str,
        file_hash: str,
        *,
        replaces: int | None,
        workspace_id: str | None,
        source_id: str | None,
    ) -> int:
        """Write the document and its chunks in one short transaction, after all slow work."""
        filename = os.path.basename(file_path)
        # The workspace the document belongs to, so row-level security checks every
        # write in this transaction against it. No workspace means none to check.
        scope = workspace_id or ALL_WORKSPACES
        row: dict[str, Any] = {
            'content': (document.text or document.chunks[0]['text'])[:1000],
            'metadata': _document_metadata(filename, file_path, document.chunks, len(chunks)),
            'content_hash': file_hash,
            'doc_type': document.doc_type.value,
            'chunker_version': document.chunker_version,
            'language': _detect_language(document.text) if document.text else None,
            'source_id': source_id,
        }
        with self._db.get_connection(scope=scope) as conn:
            if replaces is None:
                doc_id = self._db.documents.insert(
                    filename=filename, workspace_id=workspace_id, conn=conn, scope=scope, **row
                )
            else:
                # The row keeps its id, so that citations of it stay valid.
                doc_id = replaces
                self._db.documents.retire_chunks(doc_id, conn=conn, scope=scope)
                if not self._db.documents.update(doc_id, conn=conn, scope=scope, **row):
                    # Raised inside the transaction, so the retired chunks come back.
                    raise CannotIngest(f"'{filename}' was uploaded by a user while it was being read")
            for chunk in chunks:
                chunk['doc_id'] = doc_id
            self._db.documents.insert_chunks(chunks, conn=conn, scope=scope)
        return doc_id


# ============================================================================
# MODULE-LEVEL INSTANCE
# ============================================================================

# Create a singleton instance for use across the application
doc_processor = DocumentProcessor()
logger.debug("Created module-level doc_processor instance")
