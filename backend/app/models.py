"""Database models (SQLModel). Works on SQLite and PostgreSQL."""
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import Column, Text, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(index=True, unique=True)
    full_name: str = ""
    hashed_password: str
    role: str = "user"  # "admin" | "user"
    # Google account id ("sub" claim) when the user signed in with Google;
    # NULL for password-only accounts. Linking is by verified email.
    google_sub: Optional[str] = Field(default=None, index=True, unique=True)
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class Document(SQLModel, table=True):
    # Duplicate detection is scoped per owner: two users may upload the
    # same file into their own workspaces. (NULL owner = shared library;
    # SQL treats NULLs as distinct, so the API also checks shared dupes.)
    __table_args__ = (
        UniqueConstraint("owner_id", "content_hash", name="uq_document_owner_content_hash"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    filename: str
    file_size: int
    content_hash: str = Field(index=True)
    # Per-user workspace: owner_id set = private to that user ONLY (admins
    # see aggregate counts/storage, never the content). NULL = shared
    # company library, the original
    # enterprise behavior; admin uploads are shared, user uploads private.
    owner_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    stored_path: str = ""
    upload_time: datetime = Field(default_factory=utcnow)
    # uploaded -> parsing -> (ocr, scanned PDFs only) -> chunking -> indexing -> indexed | failed
    status: str = "uploaded"
    error_message: Optional[str] = None
    chunk_count: int = 0
    uploaded_by: Optional[int] = Field(default=None, foreign_key="user.id")
    # Document-level access control: "all" (every signed-in user),
    # "admin_only", or "restricted" (admins + allowed_user_ids_json).
    visibility: str = "all"
    allowed_user_ids_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))

    chunks: List["Chunk"] = Relationship(
        back_populates="document",
        sa_relationship_kwargs={"cascade": "all, delete, delete-orphan"},
    )


class Chunk(SQLModel, table=True):
    id: str = Field(primary_key=True)  # "{document_id}_{chunk_index}"
    document_id: int = Field(foreign_key="document.id", index=True)
    text: str = Field(sa_column=Column(Text, nullable=False))
    page_number: int = 1
    section_title: Optional[str] = None

    document: Optional[Document] = Relationship(back_populates="chunks")


class Conversation(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    title: str = "New conversation"
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    messages: List["Message"] = Relationship(
        back_populates="conversation",
        sa_relationship_kwargs={"cascade": "all, delete, delete-orphan", "order_by": "Message.id"},
    )


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    conversation_id: int = Field(foreign_key="conversation.id", index=True)
    role: str  # "user" | "assistant"
    content: str = Field(sa_column=Column(Text, nullable=False))
    trace_id: Optional[str] = None
    citations_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=utcnow)

    conversation: Optional[Conversation] = Relationship(back_populates="messages")


class Trace(SQLModel, table=True):
    id: str = Field(primary_key=True)  # UUID
    user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    query: str = Field(sa_column=Column(Text, nullable=False))
    rewritten_query: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    generated_answer: str = Field(default="", sa_column=Column(Text, nullable=False))

    faithfulness_score: Optional[float] = None
    answer_relevancy_score: Optional[float] = None
    context_precision_score: Optional[float] = None
    context_recall_score: Optional[float] = None
    evaluation_reasoning: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))

    retry_count: int = 0
    latency_ms: Optional[int] = None
    # Retrieval pipeline stages (JSON): per-stage hits/scores + latencies,
    # rendered by the admin trace detail. Bounded size, see retrieval.py.
    pipeline_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    model_name: Optional[str] = None
    timestamp: datetime = Field(default_factory=utcnow)

    referenced_chunks: List["TraceChunk"] = Relationship(
        back_populates="trace",
        sa_relationship_kwargs={"cascade": "all, delete, delete-orphan"},
    )


class TraceChunk(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    trace_id: str = Field(foreign_key="trace.id", index=True)
    chunk_id: str
    document_name: str
    page_number: int
    text: str = Field(sa_column=Column(Text, nullable=False))
    rank_score: float
    is_reranked: bool = False  # True if it survived reranking into the final context

    trace: Optional[Trace] = Relationship(back_populates="referenced_chunks")


class Feedback(SQLModel, table=True):
    """Thumbs up/down on an assistant answer (one row per user per trace)."""
    __table_args__ = (UniqueConstraint("user_id", "trace_id", name="uq_feedback_user_trace"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    trace_id: str = Field(foreign_key="trace.id", index=True)
    rating: str  # "up" | "down"
    reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class AuditLog(SQLModel, table=True):
    """Who did what: login, upload, delete, reindex, role change, feedback."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, foreign_key="user.id", index=True)
    user_email: str = ""  # snapshot, survives user deletion
    action: str = Field(index=True)  # e.g. "auth.login", "document.upload"
    target_type: str = ""
    target_id: str = ""
    details: str = Field(default="", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utcnow, index=True)
