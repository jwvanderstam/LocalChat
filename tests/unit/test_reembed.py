"""The background run that embeds again what another embedding model embedded."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src import config
from src.rag import reembed
from src.rag.reembed import Reembedder

pytestmark = pytest.mark.unit


class Repository:
    """Rows still to embed by id, and the vectors written, in the shape both repositories have."""

    def __init__(self, texts: dict[int, str]) -> None:
        self.stale = dict(texts)
        self.vectors: dict[int, list[float]] = {}

    def count_stale(self) -> int:
        return len(self.stale)

    def stale_texts(self, after, limit):
        return [(i, t) for i, t in sorted(self.stale.items()) if after is None or i > after][:limit]

    def replace_embeddings(self, vectors) -> None:
        for row_id, vector in vectors:
            self.vectors[row_id] = vector
            del self.stale[row_id]


class Client:
    """Embeds a text as its length; refuses the texts named, or everything while down."""

    def __init__(self, refuses=(), down=False, installed=True) -> None:
        self.refuses, self.down, self.installed = refuses, down, installed
        self.seen_progress: list[int | None] = []
        self.reembedder: Reembedder | None = None

    def get_embedding_model(self):
        return config.OLLAMA_EMBEDDING_MODEL if self.installed else None

    def generate_embedding(self, model, text):
        return not self.down, [1.0]

    def generate_embeddings_batch(self, model, texts):
        self.seen_progress.append(self.reembedder.progress)
        return [None if self.down or t in self.refuses else [float(len(t))] for t in texts]


def _reembedder(documents: Repository, memories: Repository, client: Client) -> Reembedder:
    client.reembedder = Reembedder(SimpleNamespace(documents=documents, memories=memories), client)
    return client.reembedder


@pytest.fixture(autouse=True)
def batches_of_two(monkeypatch):
    monkeypatch.setattr(reembed, "_BATCH_SIZE", 2)


def test_every_batch_of_documents_and_memories_gets_its_own_vectors():
    documents, memories = Repository({1: "a", 2: "bb", 5: "ccc"}), Repository({9: "dddd"})
    client = Client()
    reembedder = _reembedder(documents, memories, client)

    assert reembedder.run_once() is True

    assert documents.vectors == {1: [1.0], 2: [2.0], 5: [3.0]}
    assert memories.vectors == {9: [4.0]}
    assert client.seen_progress == [0, 50, 75]
    assert reembedder.progress is None


def test_texts_the_model_refuses_do_not_stop_the_rest_and_are_given_up_after_a_pass_without_any():
    documents = Repository({1: "bad", 2: "worse", 3: "fine"})
    reembedder = _reembedder(documents, Repository({}), Client(refuses=("bad", "worse")))

    assert reembedder.run_once() is False
    assert documents.vectors == {3: [4.0]}

    assert reembedder.run_once() is True
    assert set(documents.stale) == {1, 2}
    assert reembedder.progress is None


def test_a_model_that_does_not_answer_is_tried_again_and_the_work_stays():
    documents, client = Repository({1: "a", 2: "bb", 3: "ccc"}), Client(down=True)
    reembedder = _reembedder(documents, Repository({}), client)

    assert reembedder.run_once() is False
    assert reembedder.progress == 0

    client.down = False
    assert reembedder.run_once() is True
    assert set(documents.vectors) == {1, 2, 3}


def test_texts_missed_by_a_short_failure_are_embedded_in_the_next_pass():
    documents, client = Repository({1: "a", 2: "bb", 3: "ccc"}), Client(refuses=("a", "bb"))
    reembedder = _reembedder(documents, Repository({}), client)

    assert reembedder.run_once() is False
    assert reembedder.progress == 33

    client.refuses = ()
    assert reembedder.run_once() is True
    assert set(documents.vectors) == {1, 2, 3}


def test_nothing_is_embedded_while_the_model_is_not_installed():
    documents, client = Repository({1: "a"}), Client(installed=False)
    reembedder = _reembedder(documents, Repository({}), client)

    assert reembedder.run_once() is False

    assert client.seen_progress == []
    assert reembedder.progress == 0


def test_the_thread_ends_when_nothing_is_stale_and_stops_when_told():
    done = _reembedder(Repository({}), Repository({}), Client())
    done.start()
    done._thread.join(timeout=5)
    assert not done._thread.is_alive()

    waiting = _reembedder(Repository({1: "a"}), Repository({}), Client(installed=False))
    waiting.start()
    waiting.stop()
    assert not waiting._thread.is_alive()
