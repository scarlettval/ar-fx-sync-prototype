"""PoExtractionAdapter (FR-03, FR-06).

Extraction only *suggests* invoice fields from a purchase-order document. It never
creates an invoice: the clerk reviews the suggestion in the invoice form and submits it.
Results below the confidence threshold are flagged `needs_review`.

The mock adapter parses plain-text POs with regular expressions. A real OCR/LLM adapter
would implement the same `extract` signature.
"""
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Protocol


@dataclass
class PoExtractionResult:
    po_number: Optional[str] = None
    customer_id: Optional[int] = None
    subtotal_base: Optional[float] = None
    base_currency: Optional[str] = None
    foreign_currency: Optional[str] = None
    due_date: Optional[date] = None
    confidence: float = 0.0
    field_confidence: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


class PoExtractionAdapter(Protocol):
    def extract(self, content: bytes, filename: str) -> PoExtractionResult:
        ...


_PATTERNS = {
    "po_number": re.compile(r"\b(?:P\.?O\.?|Purchase\s+Order)\s*(?:No\.?|Number|#)?\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]{2,})", re.I),
    "customer_id": re.compile(r"\bCustomer\s*(?:ID|No\.?|Number|#)\s*[:#]?\s*(\d+)", re.I),
    "subtotal_base": re.compile(r"\b(?:Sub\s*total|Total|Amount)\s*(?:\([A-Z]{3}\))?\s*[:=]?\s*\$?\s*([\d,]+(?:\.\d{1,2})?)", re.I),
    "base_currency": re.compile(r"\bBase\s+Currency\s*[:=]?\s*([A-Z]{3})\b", re.I),
    "foreign_currency": re.compile(r"\b(?:Billing|Invoice|Foreign)\s+Currency\s*[:=]?\s*([A-Z]{3})\b", re.I),
    "due_date": re.compile(r"\bDue\s*(?:Date)?\s*[:=]?\s*(\d{4}-\d{2}-\d{2})", re.I),
}

# Weight of each field in the overall confidence. po_number matters most (FR-03).
_WEIGHTS = {
    "po_number": 0.35,
    "subtotal_base": 0.2,
    "customer_id": 0.15,
    "due_date": 0.15,
    "base_currency": 0.075,
    "foreign_currency": 0.075,
}


class MockPoExtractionAdapter:
    """Regex parser for plain-text purchase orders."""

    def extract(self, content: bytes, filename: str) -> PoExtractionResult:
        result = PoExtractionResult()
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            result.warnings.append(
                "Document is not UTF-8 text; the mock extractor only reads plain-text POs. Enter fields manually."
            )
            return result

        for name, pattern in _PATTERNS.items():
            match = pattern.search(text)
            if not match:
                result.field_confidence[name] = 0.0
                continue
            raw = match.group(1).strip()
            try:
                if name == "customer_id":
                    value = int(raw)
                elif name == "subtotal_base":
                    value = float(raw.replace(",", ""))
                elif name == "due_date":
                    value = date.fromisoformat(raw)
                elif name in ("base_currency", "foreign_currency"):
                    value = raw.upper()
                else:
                    value = raw.upper()
            except ValueError:
                result.field_confidence[name] = 0.0
                result.warnings.append(f"Found '{raw}' for {name} but could not parse it.")
                continue
            setattr(result, name, value)
            result.field_confidence[name] = 1.0

        if result.po_number is None:
            result.warnings.append("No PO number found. Invoices cannot be issued without one (FR-03).")

        result.confidence = round(
            sum(_WEIGHTS[name] * result.field_confidence.get(name, 0.0) for name in _WEIGHTS), 3
        )
        return result


def build_po_extractor(provider: str) -> PoExtractionAdapter:
    if provider == "mock":
        return MockPoExtractionAdapter()
    raise ValueError("Unsupported PO_EXTRACTION_PROVIDER value (not shown, in case a key was pasted there). Only 'mock' is implemented.")
