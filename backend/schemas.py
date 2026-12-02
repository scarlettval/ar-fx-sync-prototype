from datetime import date, datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Values Swagger UI and lazy clients fill in by default. Accepting these as an
# override_reason would silently bypass the stale-draft guardrail (NFR-01).
PLACEHOLDER_REASONS = {"string", "test", "n/a", "na", "none", "null", "override", "ok", "..."}
MIN_REASON_LENGTH = 10


def _validate_reason(value: Optional[str], *, required: bool) -> Optional[str]:
    if value is None:
        if required:
            raise ValueError("A reason is required.")
        return None
    cleaned = value.strip()
    if cleaned.lower() in PLACEHOLDER_REASONS or len(cleaned) < MIN_REASON_LENGTH:
        raise ValueError(
            f"Reason must be a real explanation of at least {MIN_REASON_LENGTH} characters, not a placeholder."
        )
    return cleaned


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
    # Optional SHA-256 from /documents/extract-po, linking the invoice to its source PO file (NFR-02).
    po_source_hash: Optional[str] = Field(default=None, min_length=64, max_length=64)
    actor_id: str = Field(default="ar_clerk", min_length=1, max_length=64)

    @model_validator(mode="after")
    def _due_not_before_issue(self):
        if self.due_date < self.issue_date:
            raise ValueError("due_date cannot be before issue_date.")
        return self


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
    fx_locked_from_stale: bool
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
    generation_failures: int = 0
    failed_invoice_ids: List[int] = []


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
    # Reviewer edits. Omit to send the copilot's text unchanged.
    edited_subject: Optional[str] = Field(default=None, min_length=1, max_length=255)
    edited_body: Optional[str] = Field(default=None, min_length=1)

    @field_validator("override_reason")
    @classmethod
    def _check_override(cls, value: Optional[str]) -> Optional[str]:
        return _validate_reason(value, required=False)


class ApproveDraftResponse(BaseModel):
    draft_id: int
    invoice_id: int
    draft_status: str
    was_edited: bool
    outbox_message_id: int
    message: str


class RejectDraftRequest(BaseModel):
    draft_id: int
    actor_id: str = Field(default="ar_manager", min_length=1, max_length=64)
    reason: str = Field(..., max_length=255)

    @field_validator("reason")
    @classmethod
    def _check_reason(cls, value: str) -> str:
        return _validate_reason(value, required=True)


class OutboxMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_id: int
    candidate_draft_id: int
    customer_id: int
    email_subject: str
    email_body: str
    channel: str
    status: str
    queued_at: datetime


# --- FX & Metrics ---

class FxRateResponse(BaseModel):
    base_currency: str
    quote_currency: str
    rate: float
    is_stale: bool


class FxVarianceResponse(BaseModel):
    invoice_id: int
    invoice_number: str
    base_currency: str
    foreign_currency: str
    locked_rate: float
    fx_locked_from_stale: bool
    current_rate: float
    current_rate_is_stale: bool
    outstanding_foreign: float
    outstanding_base_at_lock: float
    outstanding_base_at_current: float
    unrealized_gain_loss_base: float
    rate_change_pct: float


class FxExposureResponse(BaseModel):
    invoice_count: int
    locked_from_stale_count: int
    total_unrealized_gain_loss_base: float
    invoices: List[FxVarianceResponse]


class MonthlyOwedResponse(BaseModel):
    as_of_date: date
    month: str  # "YYYY-MM"
    period_start: date
    period_end: date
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

# --- PO Extraction ---

class PoExtractRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    # Provide exactly one: raw text, or the file bytes base64-encoded.
    content_text: Optional[str] = None
    content_base64: Optional[str] = None

    @model_validator(mode="after")
    def _exactly_one_content(self):
        if (self.content_text is None) == (self.content_base64 is None):
            raise ValueError("Provide exactly one of content_text or content_base64.")
        return self


class PoExtractResponse(BaseModel):
    filename: str
    source_hash: str
    po_number: Optional[str]
    customer_id: Optional[int]
    subtotal_base: Optional[float]
    base_currency: Optional[str]
    foreign_currency: Optional[str]
    due_date: Optional[date]
    confidence: float
    needs_review: bool
    field_confidence: Dict[str, float]
    warnings: List[str]


# --- Demo controls (ENABLE_DEMO_ENDPOINTS) ---

class DemoFxOutageRequest(BaseModel):
    enabled: bool


class DemoFxRateRequest(BaseModel):
    base_currency: str = Field(..., min_length=3, max_length=3)
    quote_currency: str = Field(..., min_length=3, max_length=3)
    rate: float = Field(..., gt=0)


class DemoCopilotOutageRequest(BaseModel):
    enabled: bool
