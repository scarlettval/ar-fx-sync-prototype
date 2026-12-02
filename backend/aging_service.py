"""Aging & deduplication engine (FR-01).

Evaluates open invoices against six reminder stages and asks the DraftCopilotService for
a candidate reminder. Each (invoice, stage) pair is claimed at most once through the
UNIQUE(invoice_id, aging_stage) constraint on notification_dispatches, so re-running the
engine never produces duplicate drafts. Drafts are inert: nothing is sent from here.
"""
from datetime import date, datetime, timezone
from threading import Lock
from typing import Dict, List, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from audit import record_audit_event
from config import settings
from copilot import DraftCopilotService, build_copilot
from models import CandidateDraft, Invoice, NotificationDispatch

# Maps days_until_due -> stage_key, where days_until_due = (due_date - as_of_date).days
# Example: due in 7 days -> "-7d"; due today -> "due"; due 1 day ago -> "+1d"
STAGE_RULES: Dict[int, str] = {
    7: "-7d",
    0: "due",
    -1: "+1d",
    -7: "+7d",
    -14: "+14d",
    -30: "+30d",
}

copilot_service: DraftCopilotService = build_copilot(settings.copilot_provider)

_invoice_locks_guard = Lock()
_invoice_locks: Dict[int, Lock] = {}


def _get_invoice_lock(invoice_id: int) -> Lock:
    with _invoice_locks_guard:
        if invoice_id not in _invoice_locks:
            _invoice_locks[invoice_id] = Lock()
        return _invoice_locks[invoice_id]


# Stages trigger on exact day offsets. When testing via POST /api/v1/aging/run, pass an
# explicit as_of_date to simulate -7d, due, +1d, +7d, +14d and +30d on demand.
def determine_aging_stage(due_date: date, as_of_date: date) -> Optional[str]:
    return STAGE_RULES.get((due_date - as_of_date).days)


def run_aging_evaluation(
    db: Session,
    *,
    as_of_date: Optional[date] = None,
    actor_id: str = "aging_engine",
    copilot: Optional[DraftCopilotService] = None,
) -> dict:
    """Evaluates eligible invoices, creates deduplicated candidate drafts, and records stage claims."""
    # Business dates (due dates, "today") use the server's local calendar day, not UTC.
    eval_date = as_of_date or date.today()
    copilot = copilot or copilot_service

    invoices = (
        db.query(Invoice)
        .filter(
            Invoice.archived_at.is_(None),
            Invoice.status.notin_(["paid", "void", "draft", "archived"]),
            Invoice.balance_due > 0,
        )
        .all()
    )

    created_drafts: List[int] = []
    skipped_duplicates = 0
    generation_failures: List[int] = []

    for invoice in invoices:
        stage_key = determine_aging_stage(invoice.due_date, eval_date)
        if not stage_key:
            continue

        with _get_invoice_lock(invoice.id):
            already_claimed = (
                db.query(NotificationDispatch.id)
                .filter(
                    NotificationDispatch.invoice_id == invoice.id,
                    NotificationDispatch.aging_stage == stage_key,
                )
                .first()
            )
            if already_claimed is not None:
                skipped_duplicates += 1
                continue

            # NFR-05: if the copilot is down, skip this invoice (no stage claim), log it,
            # and keep going so one failure doesn't block the whole run. A later run retries.
            try:
                content = copilot.generate_notice(invoice, stage_key)
            except Exception as exc:
                generation_failures.append(invoice.id)
                record_audit_event(
                    db,
                    actor_id=actor_id,
                    action_type="CANDIDATE_DRAFT_FAILED",
                    target_entity="invoice",
                    target_id=invoice.id,
                    new_value={"aging_stage": stage_key, "error": str(exc)},
                )
                continue

            now_utc = datetime.now(timezone.utc)
            try:
                # Savepoint: a duplicate-stage IntegrityError only undoes this invoice,
                # not drafts already created earlier in the same run.
                with db.begin_nested():
                    # The run stamps invoice.updated_at = now_utc, so the snapshot uses the
                    # same value; otherwise every new draft would look stale on approval.
                    invoice.aging_stage = stage_key
                    invoice.updated_at = now_utc
                    draft = CandidateDraft(
                        invoice_id=invoice.id,
                        aging_stage=stage_key,
                        po_number=invoice.po_number,
                        invoice_snapshot_updated_at=now_utc,
                        suggested_tone=content.suggested_tone,
                        email_subject=content.email_subject,
                        email_body=content.email_body,
                        status="pending_review",
                        created_at=now_utc,
                        updated_at=now_utc,
                    )
                    db.add(draft)
                    db.flush()
                    claim = NotificationDispatch(
                        invoice_id=invoice.id,
                        aging_stage=stage_key,
                        candidate_draft_id=draft.id,
                        dispatched_at=now_utc,
                    )
                    db.add(claim)
                    db.flush()
            except IntegrityError:
                skipped_duplicates += 1
                continue

            record_audit_event(
                db,
                actor_id=actor_id,
                action_type="CANDIDATE_DRAFT_CREATED",
                target_entity="candidate_draft",
                target_id=draft.id,
                new_value={
                    "invoice_id": invoice.id,
                    "aging_stage": stage_key,
                    "po_number": invoice.po_number,
                    "status": draft.status,
                    "dispatch_id": claim.id,
                },
            )
            created_drafts.append(draft.id)

    return {
        "as_of_date": eval_date.isoformat(),
        "invoices_evaluated": len(invoices),
        "drafts_created": len(created_drafts),
        "draft_ids": created_drafts,
        "duplicates_skipped": skipped_duplicates,
        "generation_failures": len(generation_failures),
        "failed_invoice_ids": generation_failures,
    }
