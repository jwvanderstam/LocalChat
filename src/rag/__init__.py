"""Document ingestion, chunking, embedding and context retrieval.

Re-exports the public symbols, so callers write ``from src.rag import ...``.
"""

from .loaders import DOCX_AVAILABLE, PDF_AVAILABLE
from .processor import DocumentProcessor, doc_processor

__all__ = ["DOCX_AVAILABLE", "PDF_AVAILABLE", "DocumentProcessor", "doc_processor"]
