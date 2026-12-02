from datetime import date, datetime
from typing import Any, List, Optional
from pydantic import BaseModel, ConfigDict, Field


# --- Invoices ---

class InvoiceCreate(BaseModel):
    invoice_number: str = Field(..., min_length=1, max_length=64)
    customer_id: int
    po_number: str = Field(..., min_length=1, max_length=128)
    base_currency: str = Field(default="USD", min_length=3, max_length=3)
    foreign_currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    subtotal_base: float = Field(..., gt=0)
    issue_date: date
    due_date: date


class InvoiceIssueRequest(BaseModel):
    actor_id: str = Field(default="ar_clerk", min_length=1, max_length=64)
    force_refresh: bool = False


class InvoicePaymentRequest(BaseModel):
    amount: float = Field(..., gt=0)
    actor_id: str = Field(default="ar_clerk", min_length=1, max_length=64)


class InvoiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_number: str
    customer_id: int
    po_number: str
    base_currency: str
    foreign_currency: Optional[str]
    exchange_rate_locked: Optional[float]
    subtotal_base: float
    total_foreign: Optional[float]
    balance_due: float
    issue_date: date
    due_date: date
    status: str
    aging_stage: str
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]


# --- Aging & Workbench Drafts ---

class AgingRunRequest(BaseModel):
    as_of_date: Optional[date] = None
    actor_id: str = Field(default="aging_engine", min_length=1, max_length=64)


class AgingRunResponse(BaseModel):
    as_of_date: str
    invoices_evaluated: int
    drafts_created: int
    draft_ids: List[int]
    duplicates_skipped: int


class CandidateDraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_id: int
    aging_stage: str
    po_number: str
    invoice_snapshot_updated_at: datetime
    suggested_tone: str
    email_subject: str
    email_body: str
    status: str
    created_at: datetime
    updated_at: datetime


class ApproveDraftRequest(BaseModel):
    draft_id: int
    actor_id: str = Field(default="ar_manager", min_length=1, max_length=64)
    override_reason: Optional[str] = Field(default=None, max_length=255)


class ApproveDraftResponse(BaseModel):
    draft_id: int
    invoice_id: int
    draft_status: str
    message: str


# --- FX & Metrics ---

class FxRateResponse(BaseModel):
    base_currency: str
    quote_currency: str
    rate: float
    is_stale: bool


class MonthlyOwedResponse(BaseModel):
    as_of_date: date
    open_invoice_count: int
    total_balance_due_base: float


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_timestamp: datetime
    actor_id: str
    action_type: str
    target_entity: str
    target_id: int
    old_value: Optional[Any]
    new_value: Optional[Any]
    source_hash: str