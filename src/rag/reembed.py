"""Embeds again whatever another embedding model embedded, in the background after a start.

Search reads only vectors of the configured model, so after a change of model (or an upgrade
from before ``embedding_model`` was recorded) answers can miss stored text until this has
reached it: found by its words alone, a passage ranks below those already done.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Protocol

from .. import config
from ..utils.logging_config import get_logger

if TYPE_CHECKING:
    from ..db import Database
    from ..ollama_client import OllamaClient

logger = get_logger(__name__)

_RETRY_SECONDS = 60  # until a model that is missing or not answering is tried again
_BATCH_SIZE = 32  # small: a batch is saved whole; and a question's own embedding may wait for it


class _Embedded[Id](Protocol):
    """A repository whose rows carry a vector and the name of the model that made it."""

    def stale_texts(self, after: Id | None, limit: int) -> list[tuple[Id, str]]: ...

    def replace_embeddings(self, vectors: list[tuple[Id, list[float]]]) -> None: ...


class Reembedder:
    """One daemon thread that works through the stale vectors and ends when none is left."""

    def __init__(self, db: Database, client: OllamaClient) -> None:
        self._db = db
        self._client = client
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._total = 0
        self._done = 0

    @property
    def progress(self) -> int | None:
        """Percent done, or None when every vector is of the current model."""
        return None if self._done >= self._total else 100 * self._done // self._total

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="reembed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=15)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self.run_once():
                    return
            except Exception:
                logger.exception("[Reembed] Stopped early; trying again in %ss", _RETRY_SECONDS)
            self._stop.wait(_RETRY_SECONDS)

    def run_once(self) -> bool:
        """Go through everything stale once; True when there is nothing left worth trying."""
        self._done = 0
        self._total = self._db.documents.count_stale() + self._db.memories.count_stale()
        if not self._total:
            return True
        if self._client.get_embedding_model() is None:
            return False
        logger.info("[Reembed] %d vector(s) to make with %s", self._total, config.OLLAMA_EMBEDDING_MODEL)
        if not (self._go_through(self._db.documents) and self._go_through(self._db.memories)):
            return False
        failed = self._total - self._done
        if failed > 0 and self._done:
            return False  # the model may have been away for a moment, so ask for the rest again
        if failed > 0:
            # The model answers, but in a whole pass it embedded none of these.
            logger.warning("[Reembed] %d text(s) could not be embedded; only their words find them", failed)
        self._total = 0
        logger.info("[Reembed] Done")
        return True

    def _go_through[Id](self, repository: _Embedded[Id]) -> bool:
        """Embed one repository's stale texts; False when stopped or the model does not answer."""
        after: Id | None = None
        while not self._stop.is_set():
            batch = repository.stale_texts(after, _BATCH_SIZE)
            if not batch:
                return True
            vectors = self._client.generate_embeddings_batch(
                config.OLLAMA_EMBEDDING_MODEL, [text for _, text in batch]
            )
            made = [(row[0], vector) for row, vector in zip(batch, vectors, strict=True) if vector]
            if made:
                repository.replace_embeddings(made)
                self._done += len(made)
            elif not self._client.generate_embedding(config.OLLAMA_EMBEDDING_MODEL, "test")[0]:
                return False  # the model is not answering, as opposed to refusing these texts
            after = batch[-1][0]
        return False
