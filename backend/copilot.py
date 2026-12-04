"""DraftCopilotService adapter (FR-06).

The copilot only *proposes* reminder text. Its output is always stored as an inert
`pending_review` CandidateDraft; nothing is sent until a human approves it (NFR-01).
Two implementations:
* MockDraftCopilotService (default): deterministic templates, so tests and offline demos
  never depend on an external service.
* ClaudeDraftCopilotService (COPILOT_PROVIDER=claude) or GeminiDraftCopilotService
  (COPILOT_PROVIDER=gemini): the model writes the subject line and the opening paragraph
  in the tone the aging stage calls for.

Guardrails that hold for every provider: the tone comes from the stage table, not the model; invoice
number, PO, due date and balance are filled in by code from the database, so the model
cannot misstate an amount; any API error, refusal or malformed answer raises
CopilotUnavailableError, which the aging run logs and retries on the next run (NFR-05).
"""
import json
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional, Protocol, Tuple

import httpx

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


def amount_display(invoice: Invoice) -> str:
    """Outstanding balance in the customer's (locked) currency, computed by code, never by the LLM."""
    currency_label = (invoice.foreign_currency or invoice.base_currency or "USD").upper()
    if invoice.total_foreign is not None and currency_label != invoice.base_currency:
        outstanding_foreign = float(invoice.balance_due) * float(invoice.exchange_rate_locked)
        return f"{outstanding_foreign:.2f} {currency_label}"
    return f"{float(invoice.balance_due):.2f} {invoice.base_currency}"


def build_subject(subject_prefix: str, invoice: Invoice) -> str:
    return f"{subject_prefix}: {invoice.invoice_number} (PO #{invoice.po_number})"


def build_body(opening: str, invoice: Invoice) -> str:
    """Opening text + a facts block filled in from the database + sign-off."""
    return (
        f"{opening}\n\n"
        f"Invoice Number: {invoice.invoice_number}\n"
        f"PO Number: {invoice.po_number}\n"
        f"Due Date: {invoice.due_date.isoformat()}\n"
        f"Current Balance Due: {amount_display(invoice)}\n\n"
        f"Thank you,\nAccounts Receivable"
    )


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
        return DraftContent(
            suggested_tone=tone,
            email_subject=build_subject(subject_prefix, invoice),
            email_body=build_body(body_opener, invoice),
        )


DRAFT_SYSTEM_PROMPT = """You draft accounts-receivable reminder emails for a B2B company.
A human Account Manager reviews and edits every draft before anything is sent.

Write two things:
- subject_prefix: a short subject line (max 8 words). Do not include invoice or PO numbers; they are appended automatically.
- opening: one or two short paragraphs (max 90 words) that open the email in the requested tone.

Rules:
- Do not state any amount, currency, date, invoice number or PO number. A facts block with those values is appended below your text automatically.
- Do not invent facts, threats, late fees, legal action or payment links.
- Stay professional and courteous, even for final escalations.
- No greeting name and no sign-off; both are handled elsewhere."""

DRAFT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "subject_prefix": {"type": "string"},
        "opening": {"type": "string"},
    },
    "required": ["subject_prefix", "opening"],
    "additionalProperties": False,
}

STAGE_DESCRIPTIONS: Dict[str, str] = {
    "-7d": "due in 7 days",
    "due": "due today",
    "+1d": "1 day past due",
    "+7d": "7 days past due",
    "+14d": "14 days past due",
    "+30d": "30 days past due",
}

MAX_SUBJECT_PREFIX = 120
MAX_OPENING = 1200


class LlmDraftCopilotService:
    """Shared guardrails for LLM-backed drafting. Subclasses only implement `_complete`.

    The model receives the stage, the tone and the customer ID; it returns JSON with a
    subject prefix and an opening paragraph. Code validates that answer and adds the
    invoice facts, so identifiers and amounts never come from the model.
    """

    provider_name = "LLM"

    def __init__(self) -> None:
        # Demo hook to simulate an outage without touching the network (NFR-05).
        self.fail = False

    def _complete(self, prompt: str) -> str:
        """Sends the prompt and returns the model's JSON text, or raises CopilotUnavailableError."""
        raise NotImplementedError

    def generate_notice(self, invoice: Invoice, stage_key: str) -> DraftContent:
        if self.fail:
            raise CopilotUnavailableError(f"{self.provider_name} copilot outage simulated.")
        if stage_key not in MOCK_STAGE_COPY:
            raise ValueError(f"Unknown aging stage: {stage_key}")
        tone = MOCK_STAGE_COPY[stage_key][0]

        facts = {
            "stage": STAGE_DESCRIPTIONS[stage_key],
            "tone": tone.replace("_", " "),
            "customer_id": invoice.customer_id,
            "partial_payment_received": float(invoice.balance_due) < float(invoice.subtotal_base),
        }
        text = self._complete("Draft the reminder for this invoice:\n" + json.dumps(facts))
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, TypeError) as exc:
            raise CopilotUnavailableError(f"{self.provider_name} returned malformed JSON.") from exc
        if not isinstance(data, dict):
            raise CopilotUnavailableError(f"{self.provider_name} returned malformed JSON.")

        subject_prefix = " ".join(str(data.get("subject_prefix", "")).split())
        opening = str(data.get("opening", "")).strip()
        if not subject_prefix or not opening:
            raise CopilotUnavailableError(f"{self.provider_name} returned an empty subject or opening.")
        if len(subject_prefix) > MAX_SUBJECT_PREFIX or len(opening) > MAX_OPENING:
            raise CopilotUnavailableError(f"{self.provider_name}'s draft was longer than allowed.")
        return DraftContent(
            suggested_tone=tone,
            email_subject=build_subject(subject_prefix, invoice),
            email_body=build_body(opening, invoice),
        )


class ClaudeDraftCopilotService(LlmDraftCopilotService):
    """COPILOT_PROVIDER=claude. Needs ANTHROPIC_API_KEY."""

    provider_name = "Claude"

    def __init__(self, client: Any = None, model: Optional[str] = None) -> None:
        super().__init__()
        # The client is created on first use, so a missing API key shows up as a logged
        # draft failure during an aging run instead of stopping the server from starting.
        self._client = client
        self.model = model or os.getenv("COPILOT_MODEL") or "claude-opus-5-5"

    @property
    def client(self) -> Any:
        if self._client is None:
            try:
                import anthropic  # imported here so other providers never need the package

                # Short timeout: an aging run drafts invoices one after another.
                self._client = anthropic.Anthropic(timeout=60.0, max_retries=2)
            except Exception as exc:
                raise CopilotUnavailableError(f"Claude client could not be created: {exc}") from exc
        return self._client

    def _complete(self, prompt: str) -> str:
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                system=DRAFT_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_config={
                    "effort": "low",
                    "format": {"type": "json_schema", "schema": DRAFT_SCHEMA},
                },
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except CopilotUnavailableError:
            raise
        except Exception as exc:  # anthropic.APIError and network errors alike
            raise CopilotUnavailableError(f"Claude request failed: {exc}") from exc

        if response.stop_reason == "refusal":
            raise CopilotUnavailableError("Claude declined to draft this notice.")
        if response.stop_reason == "max_tokens":
            raise CopilotUnavailableError("Claude's answer was cut off.")
        text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), None)
        if not text:
            raise CopilotUnavailableError("Claude returned no text.")
        return text


class GeminiDraftCopilotService(LlmDraftCopilotService):
    """COPILOT_PROVIDER=gemini. Needs GEMINI_API_KEY (a Google AI Studio key).

    Calls the Gemini REST API directly with httpx (already a dependency), asking for
    JSON that matches DRAFT_SCHEMA.
    """

    provider_name = "Gemini"
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        client: Optional[httpx.Client] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.client = client or httpx.Client(timeout=60.0)
        self.model = model or os.getenv("COPILOT_MODEL") or "gemini-3.5-flash-lite"
        self.api_key = api_key if api_key is not None else (
            os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
        )

    def _complete(self, prompt: str) -> str:
        if not self.api_key:
            raise CopilotUnavailableError("GEMINI_API_KEY is not set.")
        body = {
            "systemInstruction": {"parts": [{"text": DRAFT_SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {
                        "subject_prefix": {"type": "STRING"},
                        "opening": {"type": "STRING"},
                    },
                    "required": ["subject_prefix", "opening"],
                },
            },
        }
        try:
            # The key goes in a header, never in the URL, so it stays out of logs.
            response = self.client.post(
                f"{self.BASE_URL}/{self.model}:generateContent",
                headers={"x-goog-api-key": self.api_key},
                json=body,
            )
        except httpx.HTTPError as exc:
            raise CopilotUnavailableError(f"Gemini unreachable: {exc}") from exc
        if response.status_code != 200:
            # Google's error message (e.g. "API key not valid") never contains the key itself.
            try:
                detail = str(response.json()["error"]["message"])[:200]
            except (ValueError, KeyError, TypeError):
                detail = ""
            suffix = f": {detail}" if detail else "."
            raise CopilotUnavailableError(f"Gemini returned HTTP {response.status_code}{suffix}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise CopilotUnavailableError("Gemini returned a non-JSON response.") from exc
        block = (payload.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise CopilotUnavailableError(f"Gemini blocked the request ({block}).")
        candidates = payload.get("candidates") or []
        if not candidates:
            raise CopilotUnavailableError("Gemini returned no candidates.")
        finish = candidates[0].get("finishReason")
        if finish not in (None, "STOP"):
            raise CopilotUnavailableError(f"Gemini stopped early ({finish}).")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
        if not text:
            raise CopilotUnavailableError("Gemini returned no text.")
        return text


def build_copilot(provider: str) -> DraftCopilotService:
    if provider == "mock":
        return MockDraftCopilotService()
    if provider == "claude":
        return ClaudeDraftCopilotService()
    if provider == "gemini":
        return GeminiDraftCopilotService()
    raise ValueError("Unsupported COPILOT_PROVIDER value (not shown, in case a key was pasted there). Use 'mock', 'claude' or 'gemini'.")
