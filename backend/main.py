import base64
from contextlib import asynccontextmanager
import binascii
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import aging_service
from aging_service import run_aging_evaluation
from audit import compute_sha256, record_audit_event
from auth import (
    ROLE_ACCOUNT_MANAGER,
    ROLE_CFO,
    _bearer,
    authenticate,
    create_session,
    ensure_demo_users,
    get_current_user,
    require_role,
    revoke_session,
)
from config import settings
from database import Base, SessionLocal, engine, get_db
from dispatch import build_dispatch_gateway
from fx_service import FxUnavailableError, UnsupportedPairError, fx_service
from models import AuditLog, CandidateDraft, Invoice, OutboxMessage, User
from po_extraction import build_po_extractor
from schemas import (
    AgingRunRequest,
    AgingRunResponse,
    ApproveDraftRequest,
    ApproveDraftResponse,
    AuditLogResponse,
    CandidateDraftResponse,
    DemoCopilotOutageRequest,
    DemoFxOutageRequest,
    DemoFxRateRequest,
    FxExposureResponse,
    FxRateResponse,
    FxVarianceResponse,
    InvoiceCreate,
    InvoiceIssueRequest,
    InvoicePaymentRequest,
    InvoiceResponse,
    LoginRequest,
    LoginResponse,
    MonthlyOwedResponse,
    OutboxMessageResponse,
    PoExtractRequest,
    PoExtractResponse,
    RejectDraftRequest,
    UserResponse,
)

MAX_PO_DOCUMENT_BYTES = 1_000_000

dispatch_gateway = build_dispatch_gateway(settings.dispatch_provider)
po_extractor = build_po_extractor(settings.po_extraction_provider)

# Creates all tables for model classes in the database if they don't exist, that AQLAlchemy alreadt knows about. 
# It will not automatically alter an existing table if you later add a new column or change a constraint in models.py—for schema changes on an existing SQLite file, 
# you either delete ar_engine.db and recreate it (fine during local prototype development) or run a schema migration.
Base.metadata.create_all(bind=engine)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Creates the demo users (account.manager, cfo) on startup if they don't exist."""
    db = SessionLocal()
    try:
        ensure_demo_users(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="AR & FX Synchronization Engine",
    version="0.1.0",
    lifespan=lifespan,
    description="Prototype backend for AR aging, FX post-issue rate locking, human-in-the-loop drafts, and audit logging.",
)

# Lets the Vite dev server (localhost:5173) call the API from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)


def _normalize_ts(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@app.get("/health")
def health_check():
    return {"status": "ok"}


# --- Auth ---

@app.post("/api/v1/auth/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = authenticate(db, payload.username, payload.password)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect username or password.")
    token, expires_at = create_session(db, user)
    record_audit_event(
        db,
        actor_id=user.username,
        action_type="USER_LOGIN",
        target_entity="user",
        target_id=user.id,
        new_value={"role": user.role},
    )
    db.commit()
    return LoginResponse(access_token=token, expires_at=expires_at, user=UserResponse.model_validate(user))


@app.post("/api/v1/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    revoke_session(db, credentials.credentials)
    db.commit()


@app.get("/api/v1/auth/me", response_model=UserResponse)
def who_am_i(user: User = Depends(get_current_user)):
    return user


# --- Invoices ---

@app.post("/api/v1/invoices", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
def create_invoice(payload: InvoiceCreate, db: Session = Depends(get_db), user: User = Depends(require_role(ROLE_ACCOUNT_MANAGER))):
    if not payload.po_number.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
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
            actor_id=user.username,
            action_type="INVOICE_CREATED",
            target_entity="invoice",
            target_id=invoice.id,
            new_value={
                "invoice_number": invoice.invoice_number,
                "po_number": invoice.po_number,
                "subtotal_base": float(invoice.subtotal_base),
                "status": invoice.status,
                "po_source_hash": payload.po_source_hash,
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
    user: User = Depends(get_current_user),
):
    query = db.query(Invoice)
    if not include_archived:
        query = query.filter(Invoice.archived_at.is_(None))
    return query.order_by(Invoice.id.desc()).all()


@app.get("/api/v1/invoices/{invoice_id}", response_model=InvoiceResponse)
def get_invoice(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    return invoice


@app.post("/api/v1/invoices/{invoice_id}/issue", response_model=InvoiceResponse)
def issue_invoice(
    invoice_id: int,
    payload: InvoiceIssueRequest = InvoiceIssueRequest(),
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_ACCOUNT_MANAGER)),
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    if invoice.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot issue an archived invoice.")
    if not invoice.po_number or not invoice.po_number.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invoice requires a PO number.")

    try:
        fx_service.lock_rate_on_issue(
            db,
            invoice,
            actor_id=user.username,
            force_refresh=payload.force_refresh,
        )
        db.commit()
        db.refresh(invoice)
        return invoice
    except UnsupportedPairError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FxUnavailableError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))


@app.get("/api/v1/invoices/{invoice_id}/fx-variance", response_model=FxVarianceResponse)
def get_invoice_fx_variance(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    if invoice.exchange_rate_locked is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invoice has no locked FX rate yet; issue it first.",
        )
    return _variance_response(invoice)


@app.post("/api/v1/invoices/{invoice_id}/pay", response_model=InvoiceResponse)
def record_payment(
    invoice_id: int,
    payload: InvoicePaymentRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_ACCOUNT_MANAGER)),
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
        actor_id=user.username,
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
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_CFO)),
):
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice not found.")
    if invoice.archived_at is not None:
        return invoice
    # FR-05: only settled invoices (balance 0) may be archived; open receivables stay visible.
    if float(invoice.balance_due) > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot archive invoice with an outstanding balance of {float(invoice.balance_due):.2f} "
                f"{invoice.base_currency}. Only fully paid invoices can be archived (FR-05)."
            ),
        )

    now_utc = datetime.now(timezone.utc)
    old_state = {"status": invoice.status, "archived_at": None}
    invoice.archived_at = now_utc
    invoice.status = "archived"
    invoice.updated_at = now_utc

    record_audit_event(
        db,
        actor_id=user.username,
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
    user: User = Depends(get_current_user),
):
    try:
        rate, is_stale = fx_service.get_rate(base, quote, force_refresh=force_refresh)
        return FxRateResponse(
            base_currency=base.upper(),
            quote_currency=quote.upper(),
            rate=rate,
            is_stale=is_stale,
        )
    except UnsupportedPairError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FxUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))


def _variance_response(invoice: Invoice) -> FxVarianceResponse:
    try:
        variance = fx_service.calculate_unrealized_variance(invoice)
    except UnsupportedPairError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FxUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    base = invoice.base_currency.upper()
    return FxVarianceResponse(
        invoice_id=invoice.id,
        invoice_number=invoice.invoice_number,
        base_currency=base,
        foreign_currency=(invoice.foreign_currency or base).upper(),
        fx_locked_from_stale=bool(invoice.fx_locked_from_stale),
        **variance.__dict__,
    )


@app.get("/api/v1/metrics/fx-exposure", response_model=FxExposureResponse)
def get_fx_exposure(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Unrealized FX gain/loss across all open, issued invoices (internal reporting only)."""
    open_invoices = (
        db.query(Invoice)
        .filter(
            Invoice.archived_at.is_(None),
            Invoice.exchange_rate_locked.is_not(None),
            Invoice.status.notin_(["paid", "void", "draft", "archived"]),
            Invoice.balance_due > 0,
        )
        .order_by(Invoice.id.asc())
        .all()
    )
    rows = [_variance_response(inv) for inv in open_invoices]
    return FxExposureResponse(
        invoice_count=len(rows),
        locked_from_stale_count=sum(1 for row in rows if row.fx_locked_from_stale),
        total_unrealized_gain_loss_base=round(sum(row.unrealized_gain_loss_base for row in rows), 2),
        invoices=rows,
    )


# --- PO Document Extraction ---

@app.post("/api/v1/documents/extract-po", response_model=PoExtractResponse)
def extract_po(payload: PoExtractRequest, user: User = Depends(require_role(ROLE_ACCOUNT_MANAGER))):
    """Suggests invoice fields from a PO document. Creates nothing: a human reviews and submits."""
    if payload.content_text is not None:
        content = payload.content_text.encode("utf-8")
    else:
        try:
            content = base64.b64decode(payload.content_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="content_base64 is not valid base64."
            )
    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Document is empty.")
    if len(content) > MAX_PO_DOCUMENT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Document exceeds 1 MB limit.")

    result = po_extractor.extract(content, payload.filename)
    return PoExtractResponse(
        filename=payload.filename,
        source_hash=compute_sha256(content),
        po_number=result.po_number,
        customer_id=result.customer_id,
        subtotal_base=result.subtotal_base,
        base_currency=result.base_currency,
        foreign_currency=result.foreign_currency,
        due_date=result.due_date,
        confidence=result.confidence,
        needs_review=result.confidence < settings.po_confidence_threshold or result.po_number is None,
        field_confidence=result.field_confidence,
        warnings=result.warnings,
    )


# --- Aging & Workbench ---

@app.post("/api/v1/aging/run", response_model=AgingRunResponse)
def trigger_aging_run(
    payload: AgingRunRequest = AgingRunRequest(),
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_ACCOUNT_MANAGER)),
):
    result = run_aging_evaluation(
        db,
        as_of_date=payload.as_of_date,
        actor_id=user.username,
    )
    db.commit()
    return AgingRunResponse(**result)


@app.get("/api/v1/workbench/drafts", response_model=List[CandidateDraftResponse])
def list_pending_drafts(
    draft_status: str = Query(default="pending_review"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return (
        db.query(CandidateDraft)
        .filter(CandidateDraft.status == draft_status)
        .order_by(CandidateDraft.id.asc())
        .all()
    )


def _load_pending_draft(db: Session, draft_id: int, action: str) -> tuple:
    draft = db.query(CandidateDraft).filter(CandidateDraft.id == draft_id).first()
    if not draft:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate draft not found.")
    if draft.status != "pending_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Draft is already in status '{draft.status}' and cannot be {action}.",
        )
    invoice = db.query(Invoice).filter(Invoice.id == draft.invoice_id).first()
    if not invoice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated invoice not found.")
    return draft, invoice


@app.post("/api/v1/workbench/approve-draft", response_model=ApproveDraftResponse)
def approve_draft(payload: ApproveDraftRequest, db: Session = Depends(get_db), user: User = Depends(require_role(ROLE_ACCOUNT_MANAGER))):
    """The only path that queues a customer notice: a named human approves it (NFR-01)."""
    draft, invoice = _load_pending_draft(db, payload.draft_id, "approved again")

    # Guardrail 0: archived invoices are retained for records only (FR-05)
    if invoice.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflict: Invoice is archived; draft cannot be approved.",
        )

    # Guardrail 1: Invoice already paid or no balance remaining (cannot be overridden)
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
    old_value = {
        "status": draft.status,
        "email_subject": draft.email_subject,
        "email_body": draft.email_body,
    }
    new_subject = payload.edited_subject.strip() if payload.edited_subject else draft.email_subject
    new_body = payload.edited_body.strip() if payload.edited_body else draft.email_body
    was_edited = new_subject != draft.email_subject or new_body != draft.email_body

    draft.email_subject = new_subject
    draft.email_body = new_body
    draft.status = "approved"
    draft.updated_at = now_utc

    outbox_message = dispatch_gateway.enqueue_notice(db, draft, invoice)

    record_audit_event(
        db,
        actor_id=user.username,
        action_type="DRAFT_APPROVED",
        target_entity="candidate_draft",
        target_id=draft.id,
        old_value=old_value,
        new_value={
            "status": draft.status,
            "invoice_id": invoice.id,
            "override_reason": payload.override_reason,
            "was_edited": was_edited,
            "email_subject": draft.email_subject if was_edited else None,
            "email_body": draft.email_body if was_edited else None,
            "outbox_message_id": outbox_message.id,
        },
    )
    db.commit()

    return ApproveDraftResponse(
        draft_id=draft.id,
        invoice_id=invoice.id,
        draft_status=draft.status,
        was_edited=was_edited,
        outbox_message_id=outbox_message.id,
        message="Draft approved and queued in the outbox.",
    )


@app.post("/api/v1/workbench/reject-draft", response_model=CandidateDraftResponse)
def reject_draft(payload: RejectDraftRequest, db: Session = Depends(get_db), user: User = Depends(require_role(ROLE_ACCOUNT_MANAGER))):
    """Reviewer declines to send. The stage stays claimed, so the engine won't re-draft it."""
    draft, invoice = _load_pending_draft(db, payload.draft_id, "rejected")
    old_status = draft.status
    draft.status = "rejected"
    draft.updated_at = datetime.now(timezone.utc)
    record_audit_event(
        db,
        actor_id=user.username,
        action_type="DRAFT_REJECTED",
        target_entity="candidate_draft",
        target_id=draft.id,
        old_value={"status": old_status},
        new_value={"status": draft.status, "invoice_id": invoice.id, "reason": payload.reason},
    )
    db.commit()
    db.refresh(draft)
    return draft


@app.get("/api/v1/outbox", response_model=List[OutboxMessageResponse])
def list_outbox(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.query(OutboxMessage).order_by(OutboxMessage.id.desc()).limit(limit).all()


# --- Metrics & Audit ---

def _month_bounds(as_of: date) -> tuple:
    """First day of as_of's month and first day of the following month."""
    start = as_of.replace(day=1)
    next_start = (start.replace(year=start.year + 1, month=1) if start.month == 12
                  else start.replace(month=start.month + 1))
    return start, next_start


def _monthly_owed_invoices(db: Session, as_of: date) -> List[Invoice]:
    """FR-04: open, issued invoices whose due date falls in as_of's calendar month."""
    start, next_start = _month_bounds(as_of)
    return (
        db.query(Invoice)
        .filter(
            Invoice.archived_at.is_(None),
            # Drafts aren't owed yet: they have no locked rate and were never sent.
            Invoice.status.notin_(["paid", "void", "draft", "archived"]),
            Invoice.balance_due > 0,
            Invoice.due_date >= start,
            Invoice.due_date < next_start,
        )
        .order_by(Invoice.due_date.asc(), Invoice.id.asc())
        .all()
    )


@app.get("/api/v1/metrics/monthly-owed", response_model=MonthlyOwedResponse)
def get_monthly_owed(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Total Invoices Owed widget: balance due on invoices due this calendar month (FR-04)."""
    eval_date = as_of or date.today()  # local business day, matches the aging engine
    invoices = _monthly_owed_invoices(db, eval_date)
    start, next_start = _month_bounds(eval_date)
    return MonthlyOwedResponse(
        as_of_date=eval_date,
        month=start.strftime("%Y-%m"),
        period_start=start,
        period_end=next_start - timedelta(days=1),
        open_invoice_count=len(invoices),
        total_balance_due_base=round(sum(float(inv.balance_due) for inv in invoices), 2),
    )


@app.get("/api/v1/metrics/monthly-owed/invoices", response_model=List[InvoiceResponse])
def list_monthly_owed_invoices(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Drill-down behind the widget: exactly the invoices that make up the monthly total (FR-04)."""
    return _monthly_owed_invoices(db, as_of or date.today())


@app.get("/api/v1/audit-logs", response_model=List[AuditLogResponse])
def list_audit_logs(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return db.query(AuditLog).order_by(AuditLog.id.desc()).limit(limit).all()

# --- Demo controls (local demos only; disable with ENABLE_DEMO_ENDPOINTS=false) ---

demo_router = APIRouter(prefix="/api/v1/demo", tags=["demo"], dependencies=[Depends(get_current_user)])


def _mock_only(component, name: str, attribute: str = "fail"):
    if not hasattr(component, attribute):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{name} does not support this demo control.")
    return component


@demo_router.post("/fx-outage")
def demo_fx_outage(payload: DemoFxOutageRequest):
    """Simulate the FX provider going down (exercise NFR-05 stale fallback)."""
    _mock_only(fx_service.provider, "FX provider").fail = payload.enabled
    if payload.enabled:
        # Expire cached quotes so the next lookup must hit the (failing) provider.
        for base, quote in list(fx_service._cache.keys()):
            fx_service.force_stale(base, quote)
    return {"fx_outage": payload.enabled}


@demo_router.post("/fx-rate")
def demo_set_fx_rate(payload: DemoFxRateRequest):
    """Move a mock market rate to show that issued invoices keep their locked rate."""
    provider = _mock_only(fx_service.provider, "FX provider (only the mock rates can be moved)", "set_rate")
    provider.set_rate(payload.base_currency, payload.quote_currency, payload.rate)
    fx_service.force_stale(payload.base_currency, payload.quote_currency)
    return {"base_currency": payload.base_currency.upper(), "quote_currency": payload.quote_currency.upper(), "rate": payload.rate}


@demo_router.post("/copilot-outage")
def demo_copilot_outage(payload: DemoCopilotOutageRequest):
    """Simulate the draft copilot failing during an aging run."""
    _mock_only(aging_service.copilot_service, "Copilot").fail = payload.enabled
    return {"copilot_outage": payload.enabled}


if settings.enable_demo_endpoints:
    app.include_router(demo_router)
