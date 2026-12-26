"""Canonical relational data model (system of record).

Search indexes / vectors are derived data and can be rebuilt from these rows plus the
immutable originals in object storage.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, TypeDecorator, UniqueConstraint, select
from sqlalchemy.orm import DeclarativeBase, Mapped, column_property, mapped_column, relationship


def new_id() -> str:
    return uuid.uuid4().hex


class UtcDateTime(TypeDecorator):
    """SQLite drops the time zone. Put UTC back, so that a browser does not read the time as local."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


# --- Tenancy & identity ---------------------------------------------------------------


class Tenant(TimestampMixin, Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    plan: Mapped[str] = mapped_column(String(40), default="individual")
    policy: Mapped[dict[str, Any]] = mapped_column(default=dict)


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bumped on password change; tokens carrying an older value are rejected.
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    # Set only by `python -m app.platform_admin`; registration does not prove who owns an address.
    platform_admin_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Authenticator app. The secret is encrypted; it counts only once mfa_enabled_at is set.
    mfa_secret: Mapped[str | None] = mapped_column(String(300))
    mfa_enabled_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    mfa_last_step: Mapped[int | None] = mapped_column(Integer)  # the last code used, so it cannot be replayed
    mfa_recovery: Mapped[list[Any]] = mapped_column(default=list)  # hashes of unused recovery codes


class UserSession(TimestampMixin, Base):
    __tablename__ = "user_sessions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)  # the open firm
    client: Mapped[str] = mapped_column(String(200), default="")  # browser description, shown to the user
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class UserToken(TimestampMixin, Base):
    """One-time link sent to a user. Only the hash is stored."""

    __tablename__ = "user_tokens"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(10))  # reset | verify
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class Invitation(TimestampMixin, Base):
    """Someone asked to join a firm. Nothing about them is shown to the firm until they accept."""

    __tablename__ = "invitations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    emailed: Mapped[bool] = mapped_column(Boolean, default=False)  # so accepting proves the address
    invited_by: Mapped[str] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    accepted_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


ROLES = ("owner", "admin", "advocate", "staff", "reviewer")


class Membership(TimestampMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="advocate")
    status: Mapped[str] = mapped_column(String(20), default="active")
    # Calendar subscription: only a hash of the secret feed token is stored.
    calendar_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    calendar_detail: Mapped[str] = mapped_column(String(10), default="minimal")  # minimal | full
    calendar_token_created_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Daily e-mail of hearings and deadlines.
    reminders: Mapped[str] = mapped_column(String(10), default="off")  # off | minimal | full
    reminder_sent_on: Mapped[str | None] = mapped_column(String(10))  # date in India
    user: Mapped[User] = relationship()


# --- Matters ---------------------------------------------------------------------------


class Matter(TimestampMixin, Base):
    __tablename__ = "matters"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    court: Mapped[str | None] = mapped_column(String(200))
    jurisdiction: Mapped[str | None] = mapped_column(String(200))
    case_number: Mapped[str | None] = mapped_column(String(120))
    cnr: Mapped[str | None] = mapped_column(String(16))  # the case's number in the eCourts system
    practice_area: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | closed | archived
    description: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[Any]] = mapped_column(default=list)
    lead_id: Mapped[str | None] = mapped_column(String(32))  # the person responsible for the matter
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)  # since when it has not been active
    hold_reason: Mapped[str | None] = mapped_column(Text)  # while set, nothing in the matter can be deleted
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)
    parties: Mapped[list[Party]] = relationship(order_by="Party.seq", cascade="all, delete-orphan", lazy="selectin", passive_deletes=True)


class Client(TimestampMixin, Base):
    """Someone the firm acts for, or has been asked to act for."""

    __tablename__ = "clients"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(12), default="person")  # person | organisation
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(40))
    address: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


class Party(TimestampMixin, Base):
    """A party to a matter. With a client_id, it is the side the firm acts for."""

    __tablename__ = "parties"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text, default="")


class MatterNote(TimestampMixin, Base):
    __tablename__ = "matter_notes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)
    author_name: Mapped[str | None] = column_property(select(User.name).where(User.id == author_id).correlate_except(User).scalar_subquery())


class Intake(TimestampMixin, Base):
    """An enquiry before it becomes a matter: what the person said, and what was drawn from it for review."""

    __tablename__ = "intakes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | approved | declined | converted
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))  # when the person is already a client
    matter_id: Mapped[str | None] = mapped_column(ForeignKey("matters.id", ondelete="SET NULL"))
    assigned_to: Mapped[str | None] = mapped_column(String(32))
    form: Mapped[dict[str, Any]] = mapped_column(default=dict)  # see IntakeForm in schemas.py
    summary: Mapped[str | None] = mapped_column(Text)
    items: Mapped[list[Any]] = mapped_column(default=list)  # people, events, facts, issues and gaps, each with its own review
    conflict: Mapped[dict[str, Any]] = mapped_column(default=dict)  # the check made at approval, and the advocate's note
    ai_execution_id: Mapped[str | None] = mapped_column(String(32))
    reviewed_by: Mapped[str | None] = mapped_column(String(32))
    created_by: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


class MatterAccess(TimestampMixin, Base):
    __tablename__ = "matter_access"
    __table_args__ = (UniqueConstraint("matter_id", "user_id"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    permission: Mapped[str] = mapped_column(String(10), default="edit")  # view | edit | owner
    granted_by: Mapped[str | None] = mapped_column(String(32))
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


# --- Documents -------------------------------------------------------------------------


class Document(TimestampMixin, Base):
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(400))
    content_type: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_key: Mapped[str] = mapped_column(String(400))
    source: Mapped[str] = mapped_column(String(40), default="upload")
    version: Mapped[int] = mapped_column(Integer, default=1)
    doc_type: Mapped[str] = mapped_column(String(60), default="unclassified")
    doc_type_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|processing|ready|failed|quarantined
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    low_confidence_pages: Mapped[int] = mapped_column(Integer, default=0)
    parser_version: Mapped[str | None] = mapped_column(String(60))
    extracted_metadata: Mapped[dict[str, Any]] = mapped_column(default=dict)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    processed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    claimed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)  # when a worker took the job
    next_attempt_at: Mapped[datetime | None] = mapped_column(UtcDateTime)  # retry backoff
    scan_status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|clean|infected|skipped
    scan_detail: Mapped[str | None] = mapped_column(String(200))  # signature name when infected
    scanned_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    index_version: Mapped[int] = mapped_column(Integer, default=0)  # indexing.INDEX_VERSION its passages were built with


class DocumentPage(Base):
    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("document_id", "page_number"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, default="")
    extraction_method: Mapped[str] = mapped_column(String(20))  # text | ocr | none
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    low_confidence: Mapped[bool] = mapped_column(Boolean, default=False)


class DocumentPassage(Base):
    """Search index, derived from document_pages: whole paragraphs with their search terms."""

    __tablename__ = "document_passages"
    __table_args__ = (UniqueConstraint("document_id", "page_number", "seq"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    locator: Mapped[str | None] = mapped_column(String(60))  # "para 12"
    text: Mapped[str] = mapped_column(Text)
    terms: Mapped[str] = mapped_column(Text)  # stemmed words separated by spaces


# --- Chronology, tasks ------------------------------------------------------------------


class MatterEvent(TimestampMixin, Base):
    __tablename__ = "matter_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    event_date: Mapped[str | None] = mapped_column(String(10))  # ISO yyyy-mm-dd when known, else None
    date_text: Mapped[str] = mapped_column(String(120))  # date exactly as written in the source
    description: Mapped[str] = mapped_column(Text)
    actors: Mapped[list[Any]] = mapped_column(default=list)
    amounts: Mapped[list[Any]] = mapped_column(default=list)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page_number: Mapped[int | None] = mapped_column(Integer)
    source_quote: Mapped[str | None] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(10))  # ai | rule | manual
    review_status: Mapped[str] = mapped_column(String(12), default="suggested")  # suggested|approved|rejected
    conflict_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(32))
    document_name: Mapped[str | None] = column_property(
        select(Document.filename).where(Document.id == document_id).correlate_except(Document).scalar_subquery())


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="task")  # task | hearing | deadline
    title: Mapped[str] = mapped_column(String(300))
    due_date: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | done
    owner_id: Mapped[str | None] = mapped_column(String(32))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(32))
    # Where the date came from. Anything not entered by a person starts as "suggested" and
    # stays off the board and calendar until a lawyer approves it.
    origin: Mapped[str] = mapped_column(String(12), default="manual")  # manual | order_scan | calculator | direction | court_source
    review_status: Mapped[str] = mapped_column(String(12), default="approved")  # suggested | approved | rejected
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    page_number: Mapped[int | None] = mapped_column(Integer)
    source_quote: Mapped[str | None] = mapped_column(Text)
    basis: Mapped[str | None] = mapped_column(Text)  # how a computed deadline was worked out
    order_id: Mapped[str | None] = mapped_column(ForeignKey("court_orders.id", ondelete="SET NULL", name="fk_tasks_order"), index=True)
    # The last time an outside source stated the same date. Not a confirmation by the court.
    source_name: Mapped[str | None] = mapped_column(String(200))
    source_as_of: Mapped[datetime | None] = mapped_column(UtcDateTime)
    outcome: Mapped[str | None] = mapped_column(Text)  # what happened at a hearing
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    owner_name: Mapped[str | None] = column_property(select(User.name).where(User.id == owner_id).correlate_except(User).scalar_subquery())
    document_name: Mapped[str | None] = column_property(
        select(Document.filename).where(Document.id == document_id).correlate_except(Document).scalar_subquery())


class CourtOrder(TimestampMixin, Base):
    __tablename__ = "court_orders"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    hearing_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL", use_alter=True, name="fk_court_orders_hearing"))
    order_date: Mapped[str | None] = mapped_column(String(10))
    date_confirmed: Mapped[bool] = mapped_column(Boolean, default=True)  # false while the date was only read from the document
    title: Mapped[str] = mapped_column(String(300))
    judge: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(12))  # manual | document | court_source
    source_name: Mapped[str | None] = mapped_column(String(200))
    source_as_of: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_by: Mapped[str] = mapped_column(String(32))
    document_name: Mapped[str | None] = column_property(
        select(Document.filename).where(Document.id == document_id).correlate_except(Document).scalar_subquery())


class CourtWatch(TimestampMixin, Base):
    """Whether a matter is compared with the court data source, and how the last check went."""

    __tablename__ = "court_watches"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    source_name: Mapped[str | None] = mapped_column(String(200))
    last_tried_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_ok_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    found: Mapped[bool | None] = mapped_column(Boolean)
    as_of: Mapped[datetime | None] = mapped_column(UtcDateTime)
    listing: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Notification(TimestampMixin, Base):
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    read_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    matter_title: Mapped[str | None] = column_property(select(Matter.title).where(Matter.id == matter_id).correlate_except(Matter).scalar_subquery())


class Fact(TimestampMixin, Base):
    """Something a document or a person says happened. Recording it does not mean that it is true."""

    __tablename__ = "facts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(12), default="fact")  # allegation | admission | denial | fact
    side: Mapped[str] = mapped_column(String(12), default="unknown")  # claimant | defendant | other | unknown
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page_number: Mapped[int | None] = mapped_column(Integer)
    source_quote: Mapped[str | None] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(10))  # ai | rule | manual
    review_status: Mapped[str] = mapped_column(String(12), default="suggested")  # suggested | approved | rejected
    checks: Mapped[list[Any]] = mapped_column(default=list)
    reviewed_by: Mapped[str | None] = mapped_column(String(32))
    document_name: Mapped[str | None] = column_property(
        select(Document.filename).where(Document.id == document_id).correlate_except(Document).scalar_subquery())


class EvidenceLink(TimestampMixin, Base):
    """What one page of a document has to do with one fact."""

    __tablename__ = "evidence_links"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    fact_id: Mapped[str] = mapped_column(ForeignKey("facts.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)
    relation: Mapped[str] = mapped_column(String(12))  # supports | contradicts | mentions
    explanation: Mapped[str | None] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(10))
    review_status: Mapped[str] = mapped_column(String(12), default="suggested")
    reviewed_by: Mapped[str | None] = mapped_column(String(32))


class Finding(TimestampMixin, Base):
    """A possible inconsistency between statements, or evidence that seems to be missing. Never a conclusion."""

    __tablename__ = "findings"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # inconsistency | missing
    text: Mapped[str] = mapped_column(Text)
    citations: Mapped[list[Any]] = mapped_column(default=list)  # document_id, filename, page_number, quote
    checks: Mapped[list[Any]] = mapped_column(default=list)
    origin: Mapped[str] = mapped_column(String(10))
    review_status: Mapped[str] = mapped_column(String(12), default="suggested")
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(32))


class CourtHoliday(TimestampMixin, Base):
    """A day a court is closed. court == "" means every court the chambers appears in."""

    __tablename__ = "court_holidays"
    __table_args__ = (UniqueConstraint("tenant_id", "court", "holiday_date"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    court: Mapped[str] = mapped_column(String(200), default="")
    holiday_date: Mapped[str] = mapped_column(String(10), index=True)
    description: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(32))


# --- AI outputs & drafts ----------------------------------------------------------------


class Conversation(TimestampMixin, Base):
    """A series of questions about one matter. Private to the person who asked them."""

    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class AIExecution(TimestampMixin, Base):
    __tablename__ = "ai_executions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str | None] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(32))
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id", ondelete="SET NULL"), index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), index=True)  # the job it ran in, if any
    workflow: Mapped[str] = mapped_column(String(40))  # matter_qa | chronology | research_note
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(40))
    query: Mapped[str | None] = mapped_column(Text)
    retrieved_source_ids: Mapped[list[Any]] = mapped_column(default=list)
    output: Mapped[dict[str, Any]] = mapped_column(default=dict)
    validation: Mapped[dict[str, Any]] = mapped_column(default=dict)
    review_status: Mapped[str] = mapped_column(String(12), default="unreviewed")  # unreviewed|accepted|rejected
    feedback: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    usage: Mapped[dict[str, Any]] = mapped_column(default=dict)
    cleared_at: Mapped[datetime | None] = mapped_column(UtcDateTime)  # question and output removed; see retention.py


class AIUsage(TimestampMixin, Base):
    """One model call. Kept when the matter is deleted, because limits and costs depend on it."""

    __tablename__ = "ai_usage"
    __table_args__ = (Index("ix_ai_usage_tenant_created", "tenant_id", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    matter_id: Mapped[str | None] = mapped_column(ForeignKey("matters.id", ondelete="SET NULL"))
    job_id: Mapped[str | None] = mapped_column(String(32), index=True)
    workflow: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str | None] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(32), index=True)  # who started it; it runs with their access
    correlation_id: Mapped[str | None] = mapped_column(String(64))  # of the request that started it, for tracing
    plan_step_id: Mapped[str | None] = mapped_column(String(32), index=True)  # the step of a plan that this job carries out
    kind: Mapped[str] = mapped_column(String(40))
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued|running|succeeded|failed|cancelled
    progress_done: Mapped[int] = mapped_column(Integer, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    not_before: Mapped[datetime | None] = mapped_column(UtcDateTime)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class Plan(TimestampMixin, Base):
    """A request that takes several workflows. It runs with the access of the person who asked."""

    __tablename__ = "plans"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(32))
    request: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="proposed", index=True)  # proposed|running|waiting|done|failed|cancelled
    origin: Mapped[str] = mapped_column(String(10))  # ai | rule: how the steps were first chosen
    notice: Mapped[str | None] = mapped_column(Text)
    not_possible: Mapped[list[Any]] = mapped_column(default=list)  # parts of the request that no workflow does
    ai_execution_id: Mapped[str | None] = mapped_column(String(32))
    steps: Mapped[list[PlanStep]] = relationship(order_by="PlanStep.position", cascade="all, delete-orphan", passive_deletes=True)


class PlanStep(TimestampMixin, Base):
    __tablename__ = "plan_steps"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))  # a kind of job, or "review": a pause until a lawyer decides
    why: Mapped[str] = mapped_column(Text, default="")
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|running|waiting|done|failed|cancelled
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    decided_by: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)


class Draft(TimestampMixin, Base):
    __tablename__ = "drafts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    matter_id: Mapped[str | None] = mapped_column(ForeignKey("matters.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30), default="research_note")
    title: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)  # markdown; always a draft until approved by a lawyer
    sources: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft | approved
    ai_execution_id: Mapped[str | None] = mapped_column(String(32))
    created_by: Mapped[str] = mapped_column(String(32))
    approved_by: Mapped[str | None] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    model_review: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # doubts from the last second reading, and the version it read
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


class DraftVersion(TimestampMixin, Base):
    """An earlier text of a draft. The current text is on the draft itself."""

    __tablename__ = "draft_versions"
    __table_args__ = (UniqueConstraint("draft_id", "number"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey("drafts.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12))
    replaced_by: Mapped[str] = mapped_column(String(32))  # who made the next version; created_at is when


class DraftTemplate(TimestampMixin, Base):
    """A firm's own template. See templates.py for the fields that a body can use."""

    __tablename__ = "draft_templates"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


# --- Public legal corpus (shared, not tenant data) -------------------------------------


class LegalSource(TimestampMixin, Base):
    """Source registry: rights and access terms are recorded before anything is ingested."""

    __tablename__ = "legal_sources"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    owner: Mapped[str | None] = mapped_column(String(200))
    canonical_url: Mapped[str | None] = mapped_column(String(500))
    document_types: Mapped[list[Any]] = mapped_column(default=list)
    jurisdiction: Mapped[str | None] = mapped_column(String(200))
    access_method: Mapped[str] = mapped_column(String(40), default="manual_upload")
    terms_reviewed_by: Mapped[str | None] = mapped_column(String(200))
    terms_review_date: Mapped[str | None] = mapped_column(String(10))
    commercial_use: Mapped[str] = mapped_column(String(10), default="unknown")  # allowed|restricted|unknown
    redistribution: Mapped[str] = mapped_column(String(10), default="unknown")
    attribution: Mapped[str | None] = mapped_column(Text)
    rate_limits: Mapped[str | None] = mapped_column(String(200))
    update_frequency: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    last_checked: Mapped[datetime | None] = mapped_column(UtcDateTime)


class LegalAuthority(TimestampMixin, Base):
    __tablename__ = "legal_authorities"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    source_id: Mapped[str] = mapped_column(ForeignKey("legal_sources.id"), index=True)
    authority_type: Mapped[str] = mapped_column(String(20))  # act | judgment | rule | notification
    title: Mapped[str] = mapped_column(String(500))
    citation: Mapped[str | None] = mapped_column(String(300), index=True)
    court_or_issuer: Mapped[str | None] = mapped_column(String(200), index=True)
    jurisdiction: Mapped[str | None] = mapped_column(String(200))
    decision_date: Mapped[str | None] = mapped_column(String(10))
    effective_date: Mapped[str | None] = mapped_column(String(10))
    publication_date: Mapped[str | None] = mapped_column(String(10))
    source_url: Mapped[str | None] = mapped_column(String(800))
    retrieved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_key: Mapped[str] = mapped_column(String(400))
    version: Mapped[int] = mapped_column(Integer, default=1)
    supersedes_id: Mapped[str | None] = mapped_column(String(32))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    parser_version: Mapped[str | None] = mapped_column(String(60))
    # Uploaded files are scanned and parsed by the worker; only "ready" authorities can be found or cited.
    status: Mapped[str] = mapped_column(String(12), default="queued")  # queued | ready | failed | quarantined
    error: Mapped[str | None] = mapped_column(Text)
    scan_status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | clean | infected | skipped
    processed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    index_version: Mapped[int] = mapped_column(Integer, default=0)


class Provision(Base):
    """One section of an Act, or one rule under an Order, in one version of the Act."""

    __tablename__ = "provisions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    authority_id: Mapped[str] = mapped_column(ForeignKey("legal_authorities.id", ondelete="CASCADE"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)  # "138", "Order VII Rule 11"
    heading: Mapped[str] = mapped_column(String(300))
    page_number: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    # Recorded by a corpus administrator, always with the source. Empty means "not recorded", never "in force".
    effective_from: Mapped[str | None] = mapped_column(String(10))
    effective_to: Mapped[str | None] = mapped_column(String(10))
    amendment_note: Mapped[str | None] = mapped_column(Text)
    amendment_source: Mapped[str | None] = mapped_column(String(800))


class AuthorityName(Base):
    """Every citation an authority is known by, in comparable form (citations.key)."""

    __tablename__ = "authority_names"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    authority_id: Mapped[str] = mapped_column(ForeignKey("legal_authorities.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(120), index=True)
    citation: Mapped[str] = mapped_column(String(300))


class AuthorityCitation(Base):
    """A citation found in the text of an authority."""

    __tablename__ = "authority_citations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    authority_id: Mapped[str] = mapped_column(ForeignKey("legal_authorities.id", ondelete="CASCADE"), index=True)
    cited_key: Mapped[str] = mapped_column(String(120), index=True)
    citation: Mapped[str] = mapped_column(String(300))
    locator: Mapped[str] = mapped_column(String(60))


class AuthorityTreatment(TimestampMixin, Base):
    """How one judgment treats another. Found by rule as a suggestion; only a person can mark it verified."""

    __tablename__ = "authority_treatments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    authority_id: Mapped[str] = mapped_column(ForeignKey("legal_authorities.id", ondelete="CASCADE"), index=True)
    cited_key: Mapped[str] = mapped_column(String(120), index=True)
    citation: Mapped[str] = mapped_column(String(300))
    treatment: Mapped[str] = mapped_column(String(20))
    quote: Mapped[str] = mapped_column(Text)
    locator: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(12), default="suggested")  # suggested | verified | rejected
    reviewed_by: Mapped[str | None] = mapped_column(String(32))
    reviewed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class AuthoritySummary(TimestampMixin, Base):
    """AI summary of a judgment. Made only from the public text, so all firms share it."""

    __tablename__ = "authority_summaries"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    authority_id: Mapped[str] = mapped_column(ForeignKey("legal_authorities.id", ondelete="CASCADE"), unique=True)
    model: Mapped[str] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(40))
    index_version: Mapped[int] = mapped_column(Integer)
    output: Mapped[dict[str, Any]] = mapped_column(default=dict)
    validation: Mapped[dict[str, Any]] = mapped_column(default=dict)


class AuthorityPassage(Base):
    __tablename__ = "authority_passages"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    authority_id: Mapped[str] = mapped_column(ForeignKey("legal_authorities.id", ondelete="CASCADE"), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    locator: Mapped[str] = mapped_column(String(60))  # e.g. "p.3 ¶12" or "s. 138"
    text: Mapped[str] = mapped_column(Text)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    provision_id: Mapped[str | None] = mapped_column(ForeignKey("provisions.id", ondelete="CASCADE"), index=True)
    terms: Mapped[str] = mapped_column(Text, default="")
    term_count: Mapped[int] = mapped_column(Integer, default=0)


# --- Audit -----------------------------------------------------------------------------


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str | None] = mapped_column(String(32), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(80))
    resource_type: Mapped[str] = mapped_column(String(40))
    resource_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(12), default="success")
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    matter_id: Mapped[str | None] = mapped_column(String(32), index=True)
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)  # never put document content here
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)


class AuditSeal(Base):
    """A batch of audit events, chained to the batch before. See audit_seal.py."""

    __tablename__ = "audit_seals"
    number: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    up_to: Mapped[datetime] = mapped_column(UtcDateTime)
    events: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    key_id: Mapped[str] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class AuditSealedEvent(Base):
    # No foreign key: an entry must outlive the removal of its event, which is what it is there to show.
    __tablename__ = "audit_sealed_events"
    event_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    seal_number: Mapped[int] = mapped_column(Integer, index=True)
    position: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
