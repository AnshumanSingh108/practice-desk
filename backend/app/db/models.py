import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from pgvector.sqlalchemy import Vector
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

OWNER, ADMIN, ACCOUNTANT, CLIENT_USER = "owner", "admin", "accountant", "client_user"
ROLES = (OWNER, ADMIN, ACCOUNTANT, CLIENT_USER)
ADMIN_ROLES = (OWNER, ADMIN)


JsonType = JSON().with_variant(JSONB(), "postgresql")
EmbeddingType = JSON().with_variant(Vector(384), "postgresql")  # pgvector on Postgres, JSON list on SQLite (tests)


def new_id() -> str:
    return str(uuid.uuid4())


def now() -> datetime:
    return datetime.now(timezone.utc)


class Firm(Base):
    __tablename__ = "firms"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FirmMember(Base):
    __tablename__ = "firm_members"
    firm_id: Mapped[str] = mapped_column(ForeignKey("firms.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(20))


class Client(Base):
    __tablename__ = "clients"
    __table_args__ = (UniqueConstraint("firm_id", "name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    firm_id: Mapped[str] = mapped_column(ForeignKey("firms.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    # bumped whenever one of this workspace's documents becomes searchable; part of the answer-cache key
    index_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ClientAssignment(Base):
    __tablename__ = "client_assignments"
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)


# --- documents & jobs -------------------------------------------------------
QUEUED, PROCESSING, READY, FAILED = "queued", "processing", "ready", "failed"
DOC_STATUSES = (QUEUED, PROCESSING, READY, FAILED)
EXTRACT, INDEX = "extract", "index"
STAGES = (EXTRACT, INDEX)
J_QUEUED, J_RUNNING, J_SUCCEEDED, J_FAILED = "queued", "running", "succeeded", "failed"


class Document(Base):
    __tablename__ = "documents"
    # Same bytes twice in one workspace -> one row. Same bytes in another
    # workspace is a different document (workspaces never share data).
    __table_args__ = (UniqueConstraint("client_id", "sha256"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    firm_id: Mapped[str] = mapped_column(ForeignKey("firms.id"), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    mime: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=QUEUED)
    failed_stage: Mapped[str | None] = mapped_column(String(20), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Job(Base):
    __tablename__ = "jobs"
    # One job per (document, stage): enqueueing twice is a no-op.
    __table_args__ = (UniqueConstraint("document_id", "stage"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    firm_id: Mapped[str] = mapped_column(String(36), index=True)  # denormalised for per-firm fairness
    stage: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(20), default=J_QUEUED, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    locked_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Page(Base):
    """Per-page transcription. Written by the extract stage (delete-then-insert, so retries never duplicate)."""
    __tablename__ = "pages"
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    page_no: Mapped[int] = mapped_column(Integer, primary_key=True)  # 1-based
    method: Mapped[str] = mapped_column(String(20))  # text (PDF text layer) | ocr
    text: Mapped[str] = mapped_column(Text, default="")
    width: Mapped[float | None] = mapped_column(Float, nullable=True)  # page units the word boxes were measured in
    height: Mapped[float | None] = mapped_column(Float, nullable=True)
    words: Mapped[list | None] = mapped_column(JsonType, nullable=True)  # [text, x0, y0, x1, y1, conf, raw], boxes in 0..1


class Extraction(Base):
    """Whole-document extraction result (schema in app/extraction/schema.py). One row per document."""
    __tablename__ = "extractions"
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(10))
    data: Mapped[dict] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Chunk(Base):
    """A retrievable passage. Written by the index stage (delete-then-insert). firm_id/client_id are denormalised
    so every search can filter on the workspace without a join; search must still join documents.status='ready'."""
    __tablename__ = "chunks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    firm_id: Mapped[str] = mapped_column(String(36), index=True)
    client_id: Mapped[str] = mapped_column(String(36), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)  # position within the document, for neighbour context
    kind: Mapped[str] = mapped_column(String(20))
    section_path: Mapped[str] = mapped_column(Text, default="")
    clause_ref: Mapped[str | None] = mapped_column(String(20), nullable=True)
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    bbox: Mapped[list | None] = mapped_column(JsonType, nullable=True)  # on page_start, normalised 0..1
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(EmbeddingType, nullable=True)
    embed_model: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChatSession(Base):
    """A private conversation: only its owner (user) can read it, and it is bound to one client workspace."""
    __tablename__ = "chat_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    firm_id: Mapped[str] = mapped_column(String(36), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JsonType, nullable=True)  # assistant: found + citations
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AnswerCache(Base):
    """Cached answers, scoped by workspace. The key hashes (client, index_version, embed model, question), so a
    newly indexed document or a model change makes old entries unreachable. Never shared across clients."""
    __tablename__ = "answer_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    firm_id: Mapped[str] = mapped_column(String(36))
    client_id: Mapped[str] = mapped_column(String(36), index=True)
    index_version: Mapped[int] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(Text)
    response: Mapped[dict] = mapped_column(JsonType)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Blob(Base):
    """Durable copy of stored files (originals and OCR page images), keyed by their storage path relative to
    STORAGE_DIR. Only written when BLOB_MIRROR=true: on hosts with an ephemeral disk the local file is a cache that
    is restored from here on demand."""
    __tablename__ = "blobs"
    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
