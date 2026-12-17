"""Memory-lean ingestion tests (512 MB free-tier instances).

Regression context: uploading a ~413-chunk document on Render free
(512 MB) died mid-indexing. Ingestion must embed + store in small
batches, stream new documents instead of holding every embedding, clean
up partial vectors on failure, and reuse ONE local ONNX session.
"""
import sys
import types

from sqlmodel import Session, select

from backend.app.config import get_settings
from backend.app.database import get_engine
from backend.app.models import Chunk, Document
from backend.app.services import ingestion
from backend.app.services.embeddings import FakeEmbeddings, LocalOnnxEmbeddings


class _RecordingProvider(FakeEmbeddings):
    def __init__(self, events, fail_on_call=None):
        super().__init__()
        self.events = events
        self.fail_on_call = fail_on_call
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        self.events.append(("embed", len(texts)))
        if self.fail_on_call == self.calls:
            raise RuntimeError("boom mid-embedding")
        return super().embed(texts)


class _RecordingStore:
    def __init__(self, events):
        self.events = events
        self.added_ids = []
        self.deleted_ids = []

    def add(self, ids, embeddings, texts, metadatas, batch_size=64):
        assert len(ids) == len(embeddings) == len(texts) == len(metadatas)
        assert len(ids) <= batch_size
        self.events.append(("add", list(ids)))
        self.added_ids.extend(ids)

    def delete_ids(self, ids):
        self.events.append(("delete", list(ids)))
        self.deleted_ids.extend(ids)


def _make_doc(name, body):
    settings = get_settings()
    settings.ensure_dirs()
    (settings.upload_dir / name).write_text(body, encoding="utf-8")
    with Session(get_engine()) as session:
        doc = Document(filename=name, stored_path=name, status="uploaded",
                       file_size=len(body), content_hash=f"hash-{name}")
        session.add(doc)
        session.commit()
        session.refresh(doc)
        return doc.id


def _patch(monkeypatch, provider, store, batch_size=8):
    settings = get_settings().model_copy(update={"EMBED_BATCH_SIZE": batch_size})
    monkeypatch.setattr(ingestion, "get_settings", lambda: settings)
    monkeypatch.setattr(ingestion, "get_embedding_provider", lambda: provider)
    monkeypatch.setattr(ingestion, "get_vector_store", lambda: store)


def test_new_document_streams_in_small_batches(client, monkeypatch):
    events = []
    provider = _RecordingProvider(events)
    store = _RecordingStore(events)
    _patch(monkeypatch, provider, store, batch_size=8)
    # ~47 chunks at the pinned 1000-char chunk size.
    doc_id = _make_doc("memory-stream.txt",
                       " ".join(f"streaming batch memory word{i}" for i in range(6000)))

    ingestion.ingest_document(doc_id)

    embed_sizes = [n for kind, n in events if kind == "embed"]
    assert embed_sizes and max(embed_sizes) <= 8
    # Streamed: embed/add strictly alternate, never all embeds first.
    kinds = [kind for kind, _ in events]
    assert kinds == ["embed", "add"] * (len(kinds) // 2)
    with Session(get_engine()) as session:
        doc = session.get(Document, doc_id)
        chunk_ids = list(session.exec(
            select(Chunk.id).where(Chunk.document_id == doc_id)).all())
    assert doc.status == "indexed"
    assert doc.chunk_count == len(chunk_ids) == len(store.added_ids)
    # Order preserved end to end.
    assert store.added_ids == [f"{doc_id}_{i}" for i in range(len(chunk_ids))]


def test_failed_stream_cleans_partial_vectors(client, monkeypatch):
    events = []
    provider = _RecordingProvider(events, fail_on_call=3)
    store = _RecordingStore(events)
    _patch(monkeypatch, provider, store, batch_size=8)
    doc_id = _make_doc("memory-fail.txt",
                       " ".join(f"partial failure cleanup word{i}" for i in range(6000)))

    ingestion.ingest_document(doc_id)

    with Session(get_engine()) as session:
        doc = session.get(Document, doc_id)
        chunk_ids = list(session.exec(
            select(Chunk.id).where(Chunk.document_id == doc_id)).all())
    assert doc.status == "failed"
    assert chunk_ids == []
    # The two batches written before the failure were removed again.
    assert store.added_ids and store.deleted_ids == store.added_ids


def test_local_onnx_reuses_one_session_and_sub_batches(monkeypatch):
    created = []

    class FakeOnnx:
        def __init__(self):
            created.append(self)

        def __call__(self, texts):
            return [[0.1, 0.2] for _ in texts]

    mod = types.ModuleType(
        "chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2")
    mod.ONNXMiniLM_L6_V2 = FakeOnnx
    monkeypatch.setitem(sys.modules, mod.__name__, mod)

    provider = LocalOnnxEmbeddings(batch_size=4)
    out = provider.embed([f"text {i}" for i in range(10)])
    provider.embed(["again"])
    assert len(out) == 10
    # One ONNX session for the provider's whole life, not one per call.
    assert len(created) == 1
