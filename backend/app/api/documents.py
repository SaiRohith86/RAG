"""Document library: per-user workspaces plus the shared company library.

Regular users upload into their own private workspace (owner_id set) and
can delete/reindex only their own documents — admins cannot read, manage
or retrieve private documents either (aggregate stats only). Admin
uploads are shared (owner_id NULL) and admins manage the shared library.
Listing, retrieval and citations are scoped by services.access.can_access.
"""
import hashlib
import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlmodel import Session, func, select

from backend.app.config import SUPPORTED_EXTENSIONS, get_settings
from backend.app.database import get_session
from backend.app.deps import get_current_user, require_admin
from backend.app.models import Chunk, Document, TraceChunk, User
from backend.app.services.access import VISIBILITIES, allowed_user_ids, can_access, can_manage
from backend.app.services.audit import record_audit
from backend.app.services.ingestion import resolve_stored_path, schedule_ingestion
from backend.app.services.keyword_search import bm25_service
from backend.app.services.parsing import sniff_matches_extension
from backend.app.services.vector_store import get_vector_store

log = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])


class DocumentOut(BaseModel):
    id: int
    filename: str
    file_size: int
    status: str
    error_message: Optional[str]
    chunk_count: int
    upload_time: datetime
    visibility: str = "all"
    allowed_user_ids: List[int] = []
    # None = shared library; otherwise the owning user's id (private).
    owner_id: Optional[int] = None


def _out(d: Document) -> DocumentOut:
    return DocumentOut(id=d.id, filename=d.filename, file_size=d.file_size, status=d.status,
                       error_message=d.error_message, chunk_count=d.chunk_count, upload_time=d.upload_time,
                       visibility=d.visibility, allowed_user_ids=allowed_user_ids(d),
                       owner_id=d.owner_id)


def safe_filename(name: str) -> str:
    name = Path(name or "file").name
    name = re.sub(r"[^A-Za-z0-9._\- ]", "_", name).strip(" .") or "file"
    return name[:150]



def validate_upload(filename: str, data: bytes, max_bytes: int) -> str:
    """Returns the normalised extension or raises HTTPException with a clear message."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=415,
                            detail=f"Unsupported file type '{ext or 'none'}'. Allowed: PDF, TXT, MD, DOCX")
    if not data:
        raise HTTPException(status_code=400, detail="File is empty")
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail=f"File too large (max {max_bytes // (1024 * 1024)} MB)")
    if not sniff_matches_extension(data[:8192], ext):
        raise HTTPException(status_code=415, detail=f"File content does not look like a valid {ext} file")
    return ext


@router.get("", response_model=List[DocumentOut])
def list_documents(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    docs = session.exec(select(Document).order_by(Document.upload_time.desc())).all()
    return [_out(d) for d in docs if can_access(user, d)]


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    doc = session.get(Document, document_id)
    if not doc or not can_access(user, doc):
        raise HTTPException(status_code=404, detail="Document not found")
    return _out(doc)


class VisibilityIn(BaseModel):
    visibility: Literal["all", "admin_only", "restricted"]
    allowed_user_ids: List[int] = Field(default_factory=list, max_length=500)


@router.patch("/{document_id}/visibility", response_model=DocumentOut)
def set_visibility(document_id: int, body: VisibilityIn, admin: User = Depends(require_admin),
                   session: Session = Depends(get_session)):
    doc = session.get(Document, document_id)
    if not doc or doc.owner_id is not None:
        # Private documents are owner-only, admins included: answer 404 so
        # the response does not even confirm the document exists.
        raise HTTPException(status_code=404, detail="Document not found")
    assert body.visibility in VISIBILITIES
    doc.visibility = body.visibility
    doc.allowed_user_ids_json = json.dumps(sorted(set(body.allowed_user_ids))) \
        if body.visibility == "restricted" else None
    session.add(doc)
    session.commit()
    session.refresh(doc)
    record_audit(session, admin, "document.visibility", "document", doc.id,
                 f"{doc.filename} -> {body.visibility}")
    return _out(doc)


@router.post("", response_model=List[DocumentOut], status_code=202)
async def upload_documents(files: List[UploadFile] = File(...), user: User = Depends(get_current_user),
                           session: Session = Depends(get_session)):
    s = get_settings()
    s.ensure_dirs()
    if len(files) > 20:
        raise HTTPException(status_code=400, detail="Upload at most 20 files at a time")
    # Admin uploads join the shared library; user uploads are private.
    owner_id = None if user.role == "admin" else user.id
    if owner_id is not None and s.MAX_DOCUMENTS_PER_USER > 0:
        owned = session.exec(
            select(func.count()).select_from(Document).where(Document.owner_id == owner_id)
        ).one()
        if owned + len(files) > s.MAX_DOCUMENTS_PER_USER:
            raise HTTPException(
                status_code=403,
                detail=f"Workspace limit reached ({s.MAX_DOCUMENTS_PER_USER} documents); "
                       "delete some documents before uploading more")
    # Validate the WHOLE batch before creating anything: previously a bad
    # file late in the batch raised after earlier documents were committed
    # but before they were scheduled, stranding them at "uploaded" forever.
    prepared = []
    seen_digests = set()
    for f in files:
        data = await f.read(s.max_upload_bytes + 1)
        name = safe_filename(f.filename or "file")
        ext = validate_upload(name, data, s.max_upload_bytes)
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen_digests:
            raise HTTPException(status_code=409,
                                detail=f"'{name}' appears twice in this upload")
        seen_digests.add(digest)
        # Duplicate check scoped to this workspace (shared library for
        # admins): another user uploading the same file is not a dupe.
        owner_filter = Document.owner_id.is_(None) if owner_id is None \
            else Document.owner_id == owner_id
        existing = session.exec(
            select(Document).where(Document.content_hash == digest, owner_filter)).first()
        if existing:
            raise HTTPException(status_code=409,
                                detail=f"'{name}' was already uploaded as '{existing.filename}'")
        prepared.append((name, ext, data, digest))

    created: List[Document] = []
    for name, ext, data, digest in prepared:
        stored = s.upload_dir / f"{uuid.uuid4().hex}{ext}"
        stored.write_bytes(data)
        # Store just the filename (relative to upload_dir) so the row stays
        # valid if the app folder moves; see resolve_stored_path.
        doc = Document(filename=name, file_size=len(data), content_hash=digest, stored_path=stored.name,
                       uploaded_by=user.id, owner_id=owner_id)
        session.add(doc)
        session.commit()
        session.refresh(doc)
        created.append(doc)
        log.info("Uploaded %s (%d bytes) as document %s", name, len(data), doc.id)
        # Schedule immediately after each commit so a later failure can
        # never leave a committed document unscheduled.
        schedule_ingestion(doc.id)
        record_audit(session, user, "document.upload", "document", doc.id, doc.filename)
    return [_out(d) for d in created]


def _manageable_or_404(document_id: int, user: User, session: Session) -> Document:
    """404 if the user cannot even see it (no existence leak for private
    docs), 403 if they can see it but do not own it / are not admin."""
    doc = session.get(Document, document_id)
    if not doc or not can_access(user, doc):
        raise HTTPException(status_code=404, detail="Document not found")
    if not can_manage(user, doc):
        raise HTTPException(status_code=403, detail="You can only manage your own documents")
    return doc


@router.post("/{document_id}/reindex", response_model=DocumentOut, status_code=202)
def reindex_document(document_id: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    doc = _manageable_or_404(document_id, user, session)
    # Do NOT delete existing vectors/chunks here: ingestion swaps the index
    # only after the new one is fully built, so a failed reindex leaves the
    # document searchable. An indexed document keeps that status meanwhile.
    if doc.status != "indexed":
        doc.status = "uploaded"
    doc.error_message = None
    session.add(doc)
    session.commit()
    schedule_ingestion(doc.id)
    record_audit(session, user, "document.reindex", "document", doc.id, doc.filename)
    return _out(doc)


@router.delete("/{document_id}", status_code=204)
def delete_document(document_id: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    doc = _manageable_or_404(document_id, user, session)
    try:
        get_vector_store().delete_document(doc.id)
    except Exception as exc:
        log.warning("Vector delete failed for %s: %s", doc.id, exc)
    path = resolve_stored_path(doc.stored_path, get_settings().upload_dir)
    filename = doc.filename
    session.delete(doc)
    session.commit()
    record_audit(session, user, "document.delete", "document", document_id, filename)
    if path.exists() and get_settings().upload_dir in path.parents:
        path.unlink()
    bm25_service.reload_index(session)


@router.get("/{document_id}/detail")
def document_detail(document_id: int, user: User = Depends(get_current_user),
                    session: Session = Depends(get_session)):
    """Drawer data: metadata, chunk preview, how often cited.

    Owners see their private documents; admins see shared documents.
    Everyone else gets 403 for shared docs they can read but do not own,
    and 404 for private docs that are not theirs (admins included)."""
    doc = _manageable_or_404(document_id, user, session)
    chunks = session.exec(select(Chunk).where(Chunk.document_id == doc.id)
                          .order_by(Chunk.id).limit(20)).all()
    times_cited = session.exec(
        select(func.count()).select_from(TraceChunk)
        .where(TraceChunk.chunk_id.startswith(f"{doc.id}_"), TraceChunk.is_reranked)).one()
    return {**_out(doc).model_dump(), "times_cited": times_cited,
            "chunks": [{"id": c.id, "page_number": c.page_number,
                        "section_title": c.section_title, "text": c.text[:500]} for c in chunks]}
