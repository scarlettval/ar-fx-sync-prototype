"""DispatchGateway adapter (NFR-01).

Only the human approval endpoint calls this gateway. The mock implementation writes the
approved notice to a local `outbox_messages` table instead of sending email, so the demo
can show exactly what *would* be sent without contacting real customers.
"""
from datetime import datetime, timezone
from typing import Protocol

from sqlalchemy.orm import Session

from models import CandidateDraft, Invoice, OutboxMessage


class DispatchGateway(Protocol):
    def enqueue_notice(self, db: Session, draft: CandidateDraft, invoice: Invoice) -> OutboxMessage:
        ...


class MockOutboxGateway:
    """Queues the approved notice in the local outbox table. Never sends anything."""

    def enqueue_notice(self, db: Session, draft: CandidateDraft, invoice: Invoice) -> OutboxMessage:
        message = OutboxMessage(
            invoice_id=invoice.id,
            candidate_draft_id=draft.id,
            customer_id=invoice.customer_id,
            email_subject=draft.email_subject,
            email_body=draft.email_body,
            channel="mock_outbox",
            status="queued",
            queued_at=datetime.now(timezone.utc),
        )
        db.add(message)
        db.flush()
        return message


def build_dispatch_gateway(provider: str) -> DispatchGateway:
    if provider == "mock":
        return MockOutboxGateway()
    raise ValueError("Unsupported DISPATCH_PROVIDER value (not shown, in case a key was pasted there). Only 'mock' is implemented.")
