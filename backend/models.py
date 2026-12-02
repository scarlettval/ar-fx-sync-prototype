# defines the five tables (invoices, candidate_drafts, notification_dispatches, outbox_messages, audit_logs) 
# and their constraints (po_number, exchange_rate_locked, archived_at, and UNIQUE (invoice_id, aging_stage))

from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    Integer,
    String,
    Numeric,
    Date,
    DateTime,
    Text,
    ForeignKey,
    UniqueConstraint,
    CheckConstraint,
    Index,
    JSON,
    Boolean,
)
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator
from database import Base


class UTCDateTime(TypeDecorator):
    """Timestamps stored as UTC. SQLite drops the timezone on save, so it is re-attached on
    load; otherwise clients would read UTC times as local time."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


def utcnow():
    return datetime.now(timezone.utc)


class Invoice(Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_number = Column(String(64), unique=True, nullable=False)
    customer_id = Column(Integer, nullable=False)
    po_number = Column(String(128), nullable=False)  # Enforces FR-03

    base_currency = Column(String(3), nullable=False, default="USD")
    foreign_currency = Column(String(3), nullable=True)
    exchange_rate_locked = Column(Numeric(12, 6), nullable=True)  # Enforces FR-02
    # True when the rate was locked from a stale cached quote because the FX provider was down (NFR-05).
    fx_locked_from_stale = Column(Boolean, nullable=False, default=False)

    subtotal_base = Column(Numeric(14, 2), nullable=False)
    total_foreign = Column(Numeric(14, 2), nullable=True)
    balance_due = Column(Numeric(14, 2), nullable=False)

    issue_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=False)
    status = Column(String(20), nullable=False, default="draft")
    aging_stage = Column(String(20), nullable=False, default="current")

    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)
    archived_at = Column(UTCDateTime(), nullable=True)  # Enforces FR-05 (7-yr soft delete)

    drafts = relationship("CandidateDraft", back_populates="invoice")
    dispatches = relationship("NotificationDispatch", back_populates="invoice")

    __table_args__ = (
        CheckConstraint("length(trim(po_number)) > 0", name="ck_invoices_po_nonempty"),
        Index("idx_invoices_aging", "status", "due_date"),
        Index("idx_invoices_customer", "customer_id"),
    )


class CandidateDraft(Base):
    __tablename__ = "candidate_drafts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    aging_stage = Column(String(32), nullable=False)
    po_number = Column(String(128), nullable=False)
    invoice_snapshot_updated_at = Column(UTCDateTime(), nullable=False)

    suggested_tone = Column(String(32), nullable=False)
    email_subject = Column(String(255), nullable=False)
    email_body = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="pending_review")

    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)

    invoice = relationship("Invoice", back_populates="drafts")


class NotificationDispatch(Base):
    __tablename__ = "notification_dispatches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    aging_stage = Column(String(32), nullable=False)
    candidate_draft_id = Column(Integer, ForeignKey("candidate_drafts.id", ondelete="SET NULL"), nullable=True)
    dispatched_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    invoice = relationship("Invoice", back_populates="dispatches")

    __table_args__ = (
        UniqueConstraint("invoice_id", "aging_stage", name="uq_invoice_stage"),
    )


class OutboxMessage(Base):
    """Approved notices queued by the DispatchGateway. Written only after human approval."""

    __tablename__ = "outbox_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    candidate_draft_id = Column(
        Integer, ForeignKey("candidate_drafts.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    customer_id = Column(Integer, nullable=False)
    email_subject = Column(String(255), nullable=False)
    email_body = Column(Text, nullable=False)
    channel = Column(String(32), nullable=False, default="mock_outbox")
    status = Column(String(20), nullable=False, default="queued")
    queued_at = Column(UTCDateTime(), nullable=False, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_timestamp = Column(UTCDateTime(), nullable=False, default=utcnow)
    actor_id = Column(String(64), nullable=False)
    action_type = Column(String(64), nullable=False)
    target_entity = Column(String(64), nullable=False)
    target_id = Column(Integer, nullable=False)
    old_value = Column(JSON, nullable=True)
    new_value = Column(JSON, nullable=True)
    source_hash = Column(String(64), nullable=False)

class User(Base):
    """Demo user accounts. Roles map to the stakeholder table in the design report."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(64), unique=True, nullable=False)
    display_name = Column(String(128), nullable=False)
    role = Column(String(32), nullable=False)
    password_hash = Column(String(256), nullable=False)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    __table_args__ = (
        CheckConstraint("role IN ('account_manager', 'cfo')", name="ck_users_role"),
    )


class AuthSession(Base):
    """Bearer tokens. Only a SHA-256 of the token is stored, never the token itself."""

    __tablename__ = "auth_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    token_hash = Column(String(64), unique=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    expires_at = Column(UTCDateTime(), nullable=False)
