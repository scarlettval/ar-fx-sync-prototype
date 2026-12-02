from datetime import date, datetime, timezone
from typing import List, Optional
from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aging_service import run_aging_evaluation
from audit import record_audit_event
from database import Base, SessionLocal, engine
from fx_service import fx_service
from models import AuditLog, CandidateDraft, Invoice
from schemas import (
    AgingRunRequest,
    AgingRunResponse,
    ApproveDraftRequest,
    ApproveDraftResponse,
    AuditLogResponse,
    CandidateDraftResponse,
    FxRateResponse,
    InvoiceCreate,
    InvoiceIssueRequest,
    InvoicePaymentRequest,
    InvoiceResponse,
    MonthlyOwedResponse,
)

# Creates all tables for model classes in the database if they don't exist, that AQLAlchemy alreadt knows about. 
# It will not automatically alter an existing table if you later add a new column or change a constraint in models.py—for schema changes on an existing SQLite file, 
# you either delete ar_engine.db and recreate it (fine during local prototype development) or run a schema migration.
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="AR & FX Synchronization Engine",
    version="0.1.0",
    description="Prototype backend for AR aging, FX post-issue rate locking, human-in-the-loop drafts, and audit logging.",
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _normalize_ts(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@app.get("/health")
def health_check():
    return {"status": "ok"}


# --- Invoices ---

@app.post("/api/v1/invoices", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
def create_invoice(payload: InvoiceCreate, db: Session = Depends(get_db)):
    if not payload.po_number.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="po_number must be non-empty.",
        )

    now_utc = datetime.now(timezone.utc)
    base_ccy = payload.base_currency.upper()
    foreign_ccy = payload.foreign_currency.upper() if payload.foreign_currency else None

    invoice = Invoice(
        invoice_number=payload.invoice_number.strip(),
        customer_id=payload.customer_id,
        po_number=payload.po_number.strip(),
        base_currency=base_ccy,
        foreign_currency=foreign_ccy,
        exchange_rate_locked=None,
        subtotal_base=round(payload.subtotal_base, 2),
        total_foreign=None,
        balance_due=round(payload.subtotal_base, 2),
        issue_date=payload.issue_date,
        due_date=payload.due_date,
        status="draft",
        aging_stage="current",
        created_at=now_utc,
        updated_at=now_utc,
        archived_at=None,
    )
    db.add(invoice)

    try:
        db.flush()
        record_audit_event(
            db,
            actor_id="ar_clerk",
            action_type="INVOICE_CREATED",
            target_entity="invoice",
            target_id=invoice.id,
            new_value={
                "invoice_number": invoice.invoice_number,
                "po_number": invoice.po_number,
                "subtotal_base": float(invoice.subtotal_base),
                "status": invoice.status,
            },
        )
        db.commit()
        db.refresh(invoice)
        return invoice
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Could not create invoice (possible duplicate invoice_number or invalid PO): {exc.orig}",
        )


@app.get("/api/v1/invoices", response_model=List[InvoiceResponse])
def list_invoices(
    include_archived: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    query = db.query(Invoice)
    if not include_archived:
        query = query.filter(Invoice.archived_at.is_(None))
    return query.order_by(Invoice.id.desc()).all()


@app.get("/api/v1/invoices/{invoice_id}", response_model=InvoiceResponse)
def get_invoice(invoice_id: int, db: Session = Depends(get_db)):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    return invoice


@app.post("/api/v1/invoices/{invoice_id}/issue", response_model=InvoiceResponse)
def issue_invoice(
    invoice_id: int,
    payload: InvoiceIssueRequest = InvoiceIssueRequest(),
    db: Session = Depends(get_db),
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    if invoice.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot issue an archived invoice.")
    if not invoice.po_number or not invoice.po_number.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invoice requires a PO number.")

    try:
        fx_service.lock_rate_on_issue(
            db,
            invoice,
            actor_id=payload.actor_id,
            force_refresh=payload.force_refresh,
        )
        db.commit()
        db.refresh(invoice)
        return invoice
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@app.post("/api/v1/invoices/{invoice_id}/pay", response_model=InvoiceResponse)
def record_payment(
    invoice_id: int,
    payload: InvoicePaymentRequest,
    db: Session = Depends(get_db),
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    if invoice.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot record payment on an archived invoice.")

    current_balance = float(invoice.balance_due)
    if current_balance <= 0 or invoice.status == "paid":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Invoice is already paid in full.")

    old_state = {
        "balance_due": current_balance,
        "status": invoice.status,
    }
    now_utc = datetime.now(timezone.utc)
    new_balance = round(max(0.0, current_balance - payload.amount), 2)
    invoice.balance_due = new_balance
    invoice.status = "paid" if new_balance == 0.0 else "partially_paid"
    invoice.updated_at = now_utc

    record_audit_event(
        db,
        actor_id=payload.actor_id,
        action_type="INVOICE_PAYMENT_RECORDED",
        target_entity="invoice",
        target_id=invoice.id,
        old_value=old_state,
        new_value={
            "payment_amount": payload.amount,
            "balance_due": float(invoice.balance_due),
            "status": invoice.status,
        },
    )
    db.commit()
    db.refresh(invoice)
    return invoice


@app.delete("/api/v1/invoices/{invoice_id}", response_model=InvoiceResponse)
def soft_delete_invoice(
    invoice_id: int,
    actor_id: str = Query(default="ar_manager"),
    db: Session = Depends(get_db),
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    if invoice.archived_at is not None:
        return invoice

    now_utc = datetime.now(timezone.utc)
    old_state = {"status": invoice.status, "archived_at": None}
    invoice.archived_at = now_utc
    invoice.status = "archived"
    invoice.updated_at = now_utc

    record_audit_event(
        db,
        actor_id=actor_id,
        action_type="INVOICE_SOFT_DELETED",
        target_entity="invoice",
        target_id=invoice.id,
        old_value=old_state,
        new_value={"status": invoice.status, "archived_at": now_utc.isoformat()},
    )
    db.commit()
    db.refresh(invoice)
    return invoice


# --- FX ---

@app.get("/api/v1/fx/rate", response_model=FxRateResponse)
def get_fx_rate(
    base: str = Query(default="USD", min_length=3, max_length=3),
    quote: str = Query(default="CAD", min_length=3, max_length=3),
    force_refresh: bool = Query(default=False),
):
    try:
        rate, is_stale = fx_service.get_rate(base, quote, force_refresh=force_refresh)
        return FxRateResponse(
            base_currency=base.upper(),
            quote_currency=quote.upper(),
            rate=rate,
            is_stale=is_stale,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


# --- Aging & Workbench ---

@app.post("/api/v1/aging/run", response_model=AgingRunResponse)
def trigger_aging_run(
    payload: AgingRunRequest = AgingRunRequest(),
    db: Session = Depends(get_db),
):
    result = run_aging_evaluation(
        db,
        as_of_date=payload.as_of_date,
        actor_id=payload.actor_id,
    )
    db.commit()
    return AgingRunResponse(**result)


@app.get("/api/v1/workbench/drafts", response_model=List[CandidateDraftResponse])
def list_pending_drafts(
    draft_status: str = Query(default="pending_review"),
    db: Session = Depends(get_db),
):
    return (
        db.query(CandidateDraft)
        .filter(CandidateDraft.status == draft_status)
        .order_by(CandidateDraft.id.asc())
        .all()
    )


@app.post("/api/v1/workbench/approve-draft", response_model=ApproveDraftResponse)
def approve_draft(payload: ApproveDraftRequest, db: Session = Depends(get_db)):
    draft = db.query(CandidateDraft).filter(CandidateDraft.id == payload.draft_id).first()
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate draft not found.")
    if draft.status != "pending_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Draft is already in status '{draft.status}' and cannot be approved again.",
        )

    invoice = db.query(Invoice).filter(Invoice.id == draft.invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated invoice not found.")

    # Guardrail 1: Invoice already paid or no balance remaining
    if invoice.status == "paid" or float(invoice.balance_due) <= 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflict: Invoice is already paid in full; draft cannot be approved.",
        )

    # Guardrail 2: Invoice was modified after the draft snapshot was captured
    inv_updated = _normalize_ts(invoice.updated_at)
    snap_updated = _normalize_ts(draft.invoice_snapshot_updated_at)
    if inv_updated and snap_updated and inv_updated > snap_updated and not payload.override_reason:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflict: Invoice changed after draft generation. Provide override_reason or regenerate draft.",
        )

    now_utc = datetime.now(timezone.utc)
    old_status = draft.status
    draft.status = "approved"
    draft.updated_at = now_utc

    record_audit_event(
        db,
        actor_id=payload.actor_id,
        action_type="DRAFT_APPROVED",
        target_entity="candidate_draft",
        target_id=draft.id,
        old_value={"status": old_status},
        new_value={
            "status": draft.status,
            "invoice_id": invoice.id,
            "override_reason": payload.override_reason,
        },
    )
    db.commit()

    return ApproveDraftResponse(
        draft_id=draft.id,
        invoice_id=invoice.id,
        draft_status=draft.status,
        message="Draft approved and logged for dispatch.",
    )


# --- Metrics & Audit ---

@app.get("/api/v1/metrics/monthly-owed", response_model=MonthlyOwedResponse)
def get_monthly_owed(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db)):
    eval_date = as_of or datetime.now(timezone.utc).date()
    open_invoices = (
        db.query(Invoice)
        .filter(
            Invoice.archived_at.is_(None),
            Invoice.status.notin_(["paid", "void", "draft", "archived"]),
            Invoice.balance_due > 0,
        )
        .all()
    )
    total_owed = round(sum(float(inv.balance_due) for inv in open_invoices), 2)
    return MonthlyOwedResponse(
        as_of_date=eval_date,
        open_invoice_count=len(open_invoices),
        total_balance_due_base=total_owed,
    )


@app.get("/api/v1/audit-logs", response_model=List[AuditLogResponse])
def list_audit_logs(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db)):
    return db.query(AuditLog).order_by(AuditLog.id.desc()).limit(limit).all()