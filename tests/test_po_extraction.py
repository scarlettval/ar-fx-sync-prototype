"""FR-03 / FR-06: PO extraction suggests fields; a human must confirm them."""
import base64

from audit import compute_sha256
from helpers import invoice_payload

FULL_PO = """PURCHASE ORDER
PO Number: PO-2026-0420
Customer ID: 314
Base Currency: USD
Billing Currency: EUR
Subtotal: $12,500.00
Due Date: 2027-01-15
"""


def _extract(client, **body):
    return client.post("/api/v1/documents/extract-po", json={"filename": "po.txt", **body})


def test_complete_po_extracts_all_fields_with_full_confidence(client):
    resp = _extract(client, content_text=FULL_PO)
    assert resp.status_code == 200
    data = resp.json()
    assert data["po_number"] == "PO-2026-0420"
    assert data["customer_id"] == 314
    assert data["subtotal_base"] == 12500.00
    assert data["base_currency"] == "USD"
    assert data["foreign_currency"] == "EUR"
    assert data["due_date"] == "2027-01-15"
    assert data["confidence"] == 1.0
    assert data["needs_review"] is False
    assert data["source_hash"] == compute_sha256(FULL_PO.encode("utf-8"))


def test_partial_po_is_flagged_for_review(client):
    data = _extract(client, content_text="PO Number: PO-77-ABC\nTotal: 300.00").json()
    assert data["po_number"] == "PO-77-ABC"
    assert data["customer_id"] is None
    assert data["confidence"] < 0.8
    assert data["needs_review"] is True


def test_missing_po_number_always_needs_review(client):
    data = _extract(client, content_text="Customer ID: 5\nTotal: 10.00\nDue Date: 2027-01-01").json()
    assert data["po_number"] is None
    assert data["needs_review"] is True
    assert any("PO number" in w for w in data["warnings"])


def test_base64_upload_matches_text_upload(client):
    encoded = base64.b64encode(FULL_PO.encode("utf-8")).decode("ascii")
    assert _extract(client, content_base64=encoded).json() == _extract(client, content_text=FULL_PO).json()


def test_binary_document_returns_warning_not_error(client):
    pdf_like = base64.b64encode(b"%PDF-1.7\xff\xfe\x00binary").decode("ascii")
    data = _extract(client, content_base64=pdf_like).json()
    assert data["confidence"] == 0.0
    assert data["needs_review"] is True
    assert data["warnings"]


def test_bad_requests_are_rejected(client):
    assert _extract(client).status_code == 422  # no content
    assert _extract(client, content_text="x", content_base64="eA==").status_code == 422  # both
    assert _extract(client, content_base64="not base64!!").status_code == 422
    assert _extract(client, content_text="").status_code == 422
    assert _extract(client, content_text="a" * 1_000_001).status_code == 413


def test_extraction_creates_nothing_and_hash_links_to_invoice(client):
    data = _extract(client, content_text=FULL_PO).json()
    assert client.get("/api/v1/invoices").json() == []

    # The clerk confirms the suggestion; the hash is recorded for provenance (NFR-02).
    payload = invoice_payload(
        po_number=data["po_number"], customer_id=data["customer_id"],
        subtotal_base=data["subtotal_base"], foreign_currency=data["foreign_currency"],
        po_source_hash=data["source_hash"],
    )
    assert client.post("/api/v1/invoices", json=payload).status_code == 201
    created_log = next(l for l in client.get("/api/v1/audit-logs").json() if l["action_type"] == "INVOICE_CREATED")
    assert created_log["new_value"]["po_source_hash"] == data["source_hash"]
