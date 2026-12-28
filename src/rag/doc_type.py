"""How each type of document becomes chunks: one row per type, one path through them."""

import ctypes
import gc
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple

from .. import config
from .chunking import Chunker
from .loaders import Loader

Progress = Callable[[str], None]


class DocType(StrEnum):
    PDF          = "PDF"
    DOCX         = "DOCX"
    TXT          = "TXT"
    MD           = "MD"
    PPTX         = "PPTX"
    CODE_PYTHON  = "CODE_PYTHON"
    CODE_JS      = "CODE_JS"
    CODE_TS      = "CODE_TS"
    EMAIL        = "EMAIL"
    IMAGE        = "IMAGE"
    EXCEL        = "EXCEL"


_TYPE_BY_EXTENSION: dict[str, DocType] = {
    '.pdf':  DocType.PDF,
    '.docx': DocType.DOCX,
    '.txt':  DocType.TXT,
    '.md':   DocType.MD,
    '.pptx': DocType.PPTX,
    '.py':   DocType.CODE_PYTHON,
    '.js':   DocType.CODE_JS,
    '.ts':   DocType.CODE_TS,
    '.eml':  DocType.EMAIL,
    '.png':  DocType.IMAGE,
    '.jpg':  DocType.IMAGE,
    '.jpeg': DocType.IMAGE,
    '.gif':  DocType.IMAGE,
    '.webp': DocType.IMAGE,
    '.xlsx': DocType.EXCEL,
}


def _chunk_plain(chunker: Chunker, text: str) -> list[dict[str, Any]]:
    return [
        {'text': chunk, 'page_number': None, 'section_title': None, 'chunk_index': i}
        for i, chunk in enumerate(chunker.chunk_text(text))
    ]


class _Recipe(NamedTuple):
    # Any: a loader gives text, pages or slides, and the chunker beside it takes the same.
    load: Callable[[Loader, str], tuple[bool, Any]]
    chunk: Callable[[Chunker, Any], list[dict[str, Any]]]
    # Stored with the document, so that a change of chunker can be told from the rows.
    version: str
    min_chars: int = 0


_RECIPES: dict[DocType, _Recipe] = {
    DocType.PDF:         _Recipe(Loader.load_pdf_pages,  Chunker.chunk_pages_with_metadata, "pdf-v2"),
    DocType.DOCX:        _Recipe(Loader.load_docx_file,  _chunk_plain,                "docx-v1", 10),
    DocType.TXT:         _Recipe(Loader.load_text_file,  _chunk_plain,                "text-v1", 10),
    DocType.MD:          _Recipe(Loader.load_text_file,  _chunk_plain,                "text-v1", 10),
    DocType.PPTX:        _Recipe(Loader.load_pptx_file,  Chunker.chunk_slides,        "pptx-v1"),
    DocType.CODE_PYTHON: _Recipe(Loader.load_text_file,  Chunker.chunk_code_python,   "code-py-v1"),
    DocType.CODE_JS:     _Recipe(Loader.load_text_file,  Chunker.chunk_code_js_ts,    "code-js-v1"),
    DocType.CODE_TS:     _Recipe(Loader.load_text_file,  Chunker.chunk_code_js_ts,    "code-ts-v1"),
    DocType.EMAIL:       _Recipe(Loader.load_eml_file,   Chunker.chunk_email,         "email-v1"),
    DocType.IMAGE:       _Recipe(Loader.load_image_file, _chunk_plain,                "image-v1", 10),
    DocType.EXCEL:       _Recipe(Loader.load_excel_file, _chunk_plain,                "excel-v1", 10),
}


class CannotIngest(Exception):
    """A document that cannot be taken in, with a message for the person who uploaded it."""


@dataclass(frozen=True)
class LoadedDocument:
    chunks: list[dict[str, Any]]
    text: str | None  # None for pages and slides, which have no single text
    doc_type: DocType
    chunker_version: str


# Reading one document can take over a gigabyte, so several at once exceed the container.
_READING = threading.Lock()


def _give_back_memory() -> None:
    """Return what the last read freed: glibc otherwise keeps it with the thread that read."""
    gc.collect()
    if sys.platform == "linux" and (trim := getattr(ctypes.CDLL(None), "malloc_trim", None)):
        trim(0)


def load_chunks(file_path: str, progress: Progress | None = None) -> LoadedDocument:
    """Load a document and split it the way its type asks for, one document at a time."""
    # An image takes little memory and waits minutes on the vision model, so it does not queue.
    if _TYPE_BY_EXTENSION.get(Path(file_path).suffix.lower()) is DocType.IMAGE:
        return _load(file_path, progress)
    with _READING:
        try:
            return _load(file_path, progress)
        finally:
            _give_back_memory()


def _load(file_path: str, progress: Progress | None) -> LoadedDocument:
    path = Path(file_path)
    doc_type = _TYPE_BY_EXTENSION.get(path.suffix.lower())
    if doc_type is None:
        raise CannotIngest(f"Unsupported file type: {path.suffix.lower()}")
    recipe = _RECIPES[doc_type]

    if progress:
        progress(f"Loading {path.name}...")
    ok, content = recipe.load(Loader(), file_path)
    if not ok:
        raise CannotIngest(f"Failed to load {path.name}: {content}")
    text = content if isinstance(content, str) else None
    if text is not None and len(text.strip()) < recipe.min_chars:
        raise CannotIngest(f"Document {path.name} has insufficient content ({len(text)} chars)")

    if progress:
        progress(f"Chunking {path.name}...")
    chunks = recipe.chunk(Chunker(), content)
    if not chunks:
        raise CannotIngest(f"No chunks generated from {path.name}")
    if len(chunks) > config.MAX_DOCUMENT_CHUNKS:
        raise CannotIngest(
            f"{path.name} is too long: {len(chunks)} chunks, the limit is {config.MAX_DOCUMENT_CHUNKS}"
        )
    return LoadedDocument(chunks, text, doc_type, recipe.version)
