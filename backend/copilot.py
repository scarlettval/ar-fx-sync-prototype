"""DraftCopilotService adapter (FR-06).

The copilot only *proposes* reminder text. Its output is always stored as an inert
`pending_review` CandidateDraft; nothing is sent until a human approves it (NFR-01).
The default MockDraftCopilotService is deterministic so tests and demos never depend
on an external LLM.
"""
from dataclasses import dataclass
from typing import Dict, Protocol, Tuple

from models import Invoice


@dataclass(frozen=True)
class DraftContent:
    suggested_tone: str
    email_subject: str
    email_body: str


class DraftCopilotService(Protocol):
    def generate_notice(self, invoice: Invoice, stage_key: str) -> DraftContent:
        ...


class CopilotUnavailableError(RuntimeError):
    """Raised when the draft generator cannot produce a draft (e.g. LLM outage)."""


# stage_key -> (tone, subject_prefix, body_opener)
MOCK_STAGE_COPY: Dict[str, Tuple[str, str, str]] = {
    "-7d": (
        "friendly_reminder",
        "Upcoming Invoice Reminder",
        "This is a friendly reminder that your invoice is due in 7 days.",
    ),
    "due": (
        "due_today",
        "Invoice Due Today",
        "This is a reminder that your invoice is due today.",
    ),
    "+1d": (
        "polite_followup",
        "Invoice Past Due (1 Day)",
        "We noticed your invoice became past due yesterday and wanted to follow up.",
    ),
    "+7d": (
        "firm_followup",
        "Past Due Notice (7 Days)",
        "Your invoice is now 7 days past due. Please share a payment update or remittance details.",
    ),
    "+14d": (
        "escalation_notice",
        "Second Past Due Notice (14 Days)",
        "Your invoice is now 14 days past due. Please prioritize settlement or contact our AR team.",
    ),
    "+30d": (
        "final_escalation",
        "Urgent Past Due Notice (30 Days)",
        "Your invoice is now 30 days past due and requires immediate attention.",
    ),
}


class MockDraftCopilotService:
    """Template-based drafts. Deterministic: same invoice + stage -> same text."""

    def __init__(self) -> None:
        # Demo/test hook to simulate an LLM outage (NFR-05).
        self.fail = False

    def generate_notice(self, invoice: Invoice, stage_key: str) -> DraftContent:
        if self.fail:
            raise CopilotUnavailableError("Mock copilot is configured to fail.")
        if stage_key not in MOCK_STAGE_COPY:
            raise ValueError(f"Unknown aging stage: {stage_key}")

        tone, subject_prefix, body_opener = MOCK_STAGE_COPY[stage_key]
        currency_label = (invoice.foreign_currency or invoice.base_currency or "USD").upper()
        if invoice.total_foreign is not None and currency_label != invoice.base_currency:
            # Show the outstanding balance in the customer's (locked) currency.
            outstanding_foreign = float(invoice.balance_due) * float(invoice.exchange_rate_locked)
            amount_display = f"{outstanding_foreign:.2f} {currency_label}"
        else:
            amount_display = f"{float(invoice.balance_due):.2f} {invoice.base_currency}"

        subject = f"{subject_prefix}: {invoice.invoice_number} (PO #{invoice.po_number})"
        body = (
            f"{body_opener}\n\n"
            f"Invoice Number: {invoice.invoice_number}\n"
            f"PO Number: {invoice.po_number}\n"
            f"Due Date: {invoice.due_date.isoformat()}\n"
            f"Current Balance Due: {amount_display}\n\n"
            f"Thank you,\nAccounts Receivable"
        )
        return DraftContent(suggested_tone=tone, email_subject=subject, email_body=body)


def build_copilot(provider: str) -> DraftCopilotService:
    if provider == "mock":
        return MockDraftCopilotService()
    raise ValueError(f"Unsupported COPILOT_PROVIDER '{provider}'. Only 'mock' is implemented.")
