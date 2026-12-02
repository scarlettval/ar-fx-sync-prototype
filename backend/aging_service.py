from datetime import date, datetime, timezone
from threading import Lock
from typing import Dict, List, Optional, Tuple
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from audit import record_audit_event
from models import CandidateDraft, Invoice, NotificationDispatch

# Maps days_until_due -> (stage_key, suggested_tone, subject_prefix, body_opener)
# days_until_due = (due_date - as_of_date).days
# Example: due_date is 7 days away -> days_until_due == 7 -> "-7d"
#          due_date is today -> days_until_due == 0 -> "due"
#          due_date was 1 day ago -> days_until_due == -1 -> "+1d"
STAGE_RULES: Dict[int, Tuple[str, str, str, str]] = {
    7: (
        "-7d",
        "friendly_reminder",
        "Upcoming Invoice Reminder",
        "This is a friendly reminder that your invoice is due in 7 days.",
    ),
    0: (
        "due",
        "due_today",
        "Invoice Due Today",
        "This is a reminder that your invoice is due today.",
    ),
    -1: (
        "+1d",
        "polite_followup",
        "Invoice Past Due (1 Day)",
        "We noticed your invoice became past due yesterday and wanted to follow up.",
    ),
    -7: (
        "+7d",
        "firm_followup",
        "Past Due Notice (7 Days)",
        "Your invoice is now 7 days past due. Please share a payment update or remittance details.",
    ),
    -14: (
        "+14d",
        "escalation_notice",
        "Second Past Due Notice (14 Days)",
        "Your invoice is now 14 days past due. Please prioritize settlement or contact our AR team.",
    ),
    -30: (
        "+30d",
        "final_escalation",
        "Urgent Past Due Notice (30 Days)",
        "Your invoice is now 30 days past due and requires immediate attention.",
    ),
}

_invoice_locks_guard = Lock()
_invoice_locks: Dict[int, Lock] = {}


def _get_invoice_lock(invoice_id: int) -> Lock:
    with _invoice_locks_guard:
        if invoice_id not in _invoice_locks:
            _invoice_locks[invoice_id] = Lock()
        return _invoice_locks[invoice_id]


# Notice determine_aging_stage triggers on exact day offsets (7, 0, -1, -7, -14, -30 days relative to due_date). 
# When testing via POST /api/v1/aging/run, passing an explicit as_of_date makes it super easy to simulate -7d, due, +1d, +7d, +14d, and +30d on demand.
def determine_aging_stage(due_date: date, as_of_date: date) -> Optional[Tuple[str, str, str, str]]:
    days_until_due = (due_date - as_of_date).days
    return STAGE_RULES.get(days_until_due)


def _build_draft_copy(
    invoice: Invoice,
    stage_key: str,
    tone: str,
    subject_prefix: str,
    body_opener: str,
) -> Tuple[str, str]:
    currency_label = (invoice.foreign_currency or invoice.base_currency or "USD").upper()
    amount_display = (
        f"{float(invoice.total_foreign):.2f} {currency_label}"
        if invoice.total_foreign is not None and currency_label != invoice.base_currency
        else f"{float(invoice.balance_due):.2f} {invoice.base_currency}"
    )
    subject = f"{subject_prefix}: {invoice.invoice_number} (PO #{invoice.po_number})"
    body = (
        f"{body_opener}\n\n"
        f"Invoice Number: {invoice.invoice_number}\n"
        f"PO Number: {invoice.po_number}\n"
        f"Due Date: {invoice.due_date.isoformat()}\n"
        f"Current Balance Due: {amount_display}\n"
        f"Stage: {stage_key} | Tone: {tone}\n\n"
        f"Thank you,\nAccounts Receivable"
    )
    return subject, body


def run_aging_evaluation(
    db: Session,
    *,
    as_of_date: Optional[date] = None,
    actor_id: str = "aging_engine",
) -> dict:
    """Evaluates eligible invoices, creates deduplicated candidate drafts, and records dispatches."""
    eval_date = as_of_date or datetime.now(timezone.utc).date()

    invoices = (
        db.query(Invoice)
        .filter(
            Invoice.archived_at.is_(None),
            Invoice.status.notin_(["paid", "void", "draft"]),
            Invoice.balance_due > 0,
        )
        .all()
    )

    evaluated_count = len(invoices)
    created_drafts: List[int] = []
    skipped_duplicates: int = 0

    for invoice in invoices:
        stage_info = determine_aging_stage(invoice.due_date, eval_date)
        if not stage_info:
            continue

        stage_key, tone, subject_prefix, body_opener = stage_info
        lock = _get_invoice_lock(invoice.id)

        with lock:
            existing_dispatch = (
                db.query(NotificationDispatch)
                .filter(
                    NotificationDispatch.invoice_id == invoice.id,
                    NotificationDispatch.aging_stage == stage_key,
                )
                .first()
            )
            if existing_dispatch is not None:
                skipped_duplicates += 1
                continue

            now_utc = datetime.now(timezone.utc)
            # The aging run itself stamps invoice.updated_at = now_utc below, so the draft's
            # snapshot must use that same value; otherwise every new draft looks stale (409).
            snapshot_ts = now_utc
            subject, body = _build_draft_copy(invoice, stage_key, tone, subject_prefix, body_opener)

            draft = CandidateDraft(
                invoice_id=invoice.id,
                aging_stage=stage_key,
                po_number=invoice.po_number,
                invoice_snapshot_updated_at=snapshot_ts,
                suggested_tone=tone,
                email_subject=subject,
                email_body=body,
                status="pending_review",
                created_at=now_utc,
                updated_at=now_utc,
            )
            db.add(draft)

            try:
                db.flush()
                dispatch = NotificationDispatch(
                    invoice_id=invoice.id,
                    aging_stage=stage_key,
                    candidate_draft_id=draft.id,
                    dispatched_at=now_utc,
                )
                db.add(dispatch)
                invoice.aging_stage = stage_key
                invoice.updated_at = now_utc
                db.flush()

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
                        "dispatch_id": dispatch.id,
                    },
                )
                created_drafts.append(draft.id)
            except IntegrityError:
                db.rollback()
                skipped_duplicates += 1

    return {
        "as_of_date": eval_date.isoformat(),
        "invoices_evaluated": evaluated_count,
        "drafts_created": len(created_drafts),
        "draft_ids": created_drafts,
        "duplicates_skipped": skipped_duplicates,
    }