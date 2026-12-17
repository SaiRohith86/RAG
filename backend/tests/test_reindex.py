"""Reindex atomicity + portable stored_path regression tests.

Bug (2026-12-15): reindex deleted vectors upfront, then ingestion failed
because stored_path was an absolute path from the old app folder — the
document lost its searchable index. Reindex must now build the new index
before touching the old one, and legacy absolute paths must fall back to
the current upload_dir.
"""
from pathlib import Path

from sqlmodel import Session, select

from backend.app.config import get_settings
from backend.app.database import get_engine
from backend.app.models import Chunk, Document
from backend.app.services.ingestion import resolve_stored_path
from backend.app.services.vector_store import get_vector_store


def _upload(client, headers, name, body):
    r = client.post("/api/documents", files={"files": (name, body.encode(), "text/plain")},
                    headers=headers)
    assert r.status_code == 202, r.text
    doc_id = r.json()[0]["id"]
    doc = client.get(f"/api/documents/{doc_id}", headers=headers).json()
    assert doc["status"] == "indexed" and doc["chunk_count"] >= 1, doc
    return doc_id, doc


def _db_doc(doc_id):
    with Session(get_engine()) as session:
        doc = session.get(Document, doc_id)
        chunk_ids = list(session.exec(
            select(Chunk.id).where(Chunk.document_id == doc_id)).all())
        return doc, chunk_ids


def _set_stored_path(doc_id, value):
    with Session(get_engine()) as session:
        doc = session.get(Document, doc_id)
        doc.stored_path = value
        session.add(doc)
        session.commit()


def test_failed_reindex_preserves_chunks_and_vectors(client, admin_headers):
    body = "Atomic reindex keeps the old index searchable. " * 60
    doc_id, doc = _upload(client, admin_headers, "atomic-reindex.txt", body)
    _, chunk_ids_before = _db_doc(doc_id)
    vectors_before = get_vector_store().count()

    # Simulate the moved-folder failure: stored file no longer exists.
    _set_stored_path(doc_id, r"C:\Projects\RAG\data\uploads\does-not-exist.txt")
    r = client.post(f"/api/documents/{doc_id}/reindex", headers=admin_headers)
    assert r.status_code == 202, r.text

    after = client.get(f"/api/documents/{doc_id}", headers=admin_headers).json()
    # Still searchable (status indexed), error surfaced, nothing destroyed.
    assert after["status"] == "indexed", after
    assert "Reindex failed" in (after["error_message"] or "")
    assert after["chunk_count"] == doc["chunk_count"]
    _, chunk_ids_after = _db_doc(doc_id)
    assert chunk_ids_after == chunk_ids_before
    assert get_vector_store().count() == vectors_before


def test_legacy_absolute_stored_path_falls_back_to_upload_dir(client, admin_headers):
    body = "Legacy absolute paths resolve inside the current uploads folder. " * 40
    doc_id, doc = _upload(client, admin_headers, "legacy-path.txt", body)
    db_doc, _ = _db_doc(doc_id)
    stored_name = Path(db_doc.stored_path).name
    assert db_doc.stored_path == stored_name  # new uploads store filename only

    # Row written by an older install in a different folder.
    _set_stored_path(doc_id, rf"C:\Projects\RAG\data\uploads\{stored_name}")
    r = client.post(f"/api/documents/{doc_id}/reindex", headers=admin_headers)
    assert r.status_code == 202, r.text

    after = client.get(f"/api/documents/{doc_id}", headers=admin_headers).json()
    assert after["status"] == "indexed" and not after["error_message"], after
    assert after["chunk_count"] == doc["chunk_count"]


def test_reindex_shrink_deletes_stale_vectors(client, admin_headers):
    body = "\n\n".join(f"Paragraph {i} about shrinking indexes and stale vectors. " * 8
                        for i in range(12))
    doc_id, doc = _upload(client, admin_headers, "shrink.txt", body)
    assert doc["chunk_count"] > 1
    vectors_before = get_vector_store().count()

    db_doc, _ = _db_doc(doc_id)
    stored = resolve_stored_path(db_doc.stored_path, get_settings().upload_dir)
    stored.write_text("Now the document is tiny.", encoding="utf-8")

    r = client.post(f"/api/documents/{doc_id}/reindex", headers=admin_headers)
    assert r.status_code == 202, r.text
    after = client.get(f"/api/documents/{doc_id}", headers=admin_headers).json()
    assert after["status"] == "indexed" and after["chunk_count"] == 1, after
    _, chunk_ids = _db_doc(doc_id)
    assert chunk_ids == [f"{doc_id}_0"]
    assert get_vector_store().count() == vectors_before - (doc["chunk_count"] - 1)


def test_resolve_stored_path_variants(tmp_path):
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    (upload_dir / "abc.txt").write_text("x")
    # New style: filename only.
    assert resolve_stored_path("abc.txt", upload_dir) == upload_dir / "abc.txt"
    # Legacy Windows absolute path whose folder no longer exists.
    assert resolve_stored_path(r"C:\Projects\RAG\data\uploads\abc.txt",
                               upload_dir) == upload_dir / "abc.txt"
    # Legacy absolute path that still exists is used as-is.
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("y")
    assert resolve_stored_path(str(elsewhere), upload_dir) == elsewhere
