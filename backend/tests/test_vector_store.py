"""Stale Chroma segment handling: app + worker share one embedded Chroma dir.

When the worker indexes after the app opened the collection, queries raise
chromadb InternalError "...Error creating hnsw segment reader: Nothing found
on disk". The store must refresh its handle and retry once.
"""
import pytest
from chromadb.errors import InternalError

from backend.app.services.vector_store import VectorStore, refresh_vector_store

STALE = InternalError(
    "Error executing plan: Internal error: "
    "Error creating hnsw segment reader: Nothing found on disk")


class FakeCollection:
    def __init__(self, fail_ops=()):
        self.fail_ops = set(fail_ops)
        self.calls = []

    def _maybe_fail(self, op):
        self.calls.append(op)
        if op in self.fail_ops:
            raise STALE

    def count(self):
        self._maybe_fail("count")
        return 2

    def query(self, query_embeddings, n_results, include):
        self._maybe_fail("query")
        return {"ids": [["doc1_0", "doc1_1"]], "distances": [[0.1, 0.4]]}

    def upsert(self, **kwargs):
        self._maybe_fail("upsert")

    def get(self, ids, include):
        self._maybe_fail("get")
        return {"ids": ids, "embeddings": [[0.1, 0.2]] * len(ids)}

    def delete(self, where):
        self._maybe_fail("delete")


class FakeClient:
    def __init__(self, collection):
        self.collection = collection
        self.deleted = []

    def get_or_create_collection(self, name, metadata=None, embedding_function=None):
        return self.collection

    def delete_collection(self, name):
        self.deleted.append(name)


def make_store(collections):
    """VectorStore whose factory hands out the given collections in order."""
    made = []

    def factory(path):
        col = collections[min(len(made), len(collections) - 1)]
        client = FakeClient(col)
        made.append(client)
        return client

    return VectorStore("/tmp/fake-chroma", client_factory=factory), made


def test_query_retries_once_after_refresh_on_stale_segment():
    stale, fresh = FakeCollection(fail_ops={"query"}), FakeCollection()
    store, made = make_store([stale, fresh])
    assert store.query([0.1, 0.2], 2) == [("doc1_0", 0.9), ("doc1_1", 0.6)]
    assert len(made) == 2  # handle was recreated
    assert stale.calls == ["count", "query"]
    assert fresh.calls == ["count", "query"]


def test_count_add_delete_get_retry_on_stale_segment():
    stale = FakeCollection(fail_ops={"count", "upsert", "delete", "get"})
    fresh = FakeCollection()
    store, made = make_store([stale, fresh])
    assert store.count() == 2
    # After the first refresh the fresh handle is in use; no more failures.
    store.add(["a"], [[0.1]], ["text"], [{"document_id": 1}])
    store.delete_document(1)
    assert store.get_embeddings(["a"]) == {"a": [0.1, 0.2]}
    assert len(made) == 2


def test_non_stale_error_is_not_retried():
    class Boom(FakeCollection):
        def count(self):
            self.calls.append("count")
            raise ValueError("real bug")

    boom, fresh = Boom(), FakeCollection()
    store, made = make_store([boom, fresh])
    with pytest.raises(ValueError):
        store.count()
    assert len(made) == 1  # no refresh, error surfaces


def test_stale_error_twice_still_raises():
    stale = FakeCollection(fail_ops={"query"})
    store, made = make_store([stale, stale])
    with pytest.raises(InternalError):
        store.query([0.1, 0.2], 2)
    assert len(made) == 2  # retried exactly once


def test_refresh_recreates_handle():
    first, second = FakeCollection(), FakeCollection()
    store, made = make_store([first, second])
    store.refresh()
    assert len(made) == 2
    assert store.count() == 2
    assert second.calls == ["count"]


def test_refresh_vector_store_noop_without_singleton():
    from backend.app.services import vector_store

    vector_store.reset_vector_store_singleton()
    refresh_vector_store()  # must not create the store or raise
    assert vector_store._store is None
