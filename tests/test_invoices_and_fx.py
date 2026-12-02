def test_create_and_issue_invoice_locks_fx(client):
    payload = {
        "invoice_number": "INV-2001",
        "customer_id": 42,
        "po_number": "PO-2026-2001",
        "base_currency": "USD",
        "foreign_currency": "CAD",
        "subtotal_base": 1000.00,
        "issue_date": "2026-12-01",
        "due_date": "2026-12-08",
    }
    create_resp = client.post("/api/v1/invoices", json=payload)
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["status"] == "draft"
    assert created["exchange_rate_locked"] is None
    assert created["total_foreign"] is None

    issue_resp = client.post(f"/api/v1/invoices/{created['id']}/issue")
    assert issue_resp.status_code == 200
    issued = issue_resp.json()
    assert issued["status"] == "issued"
    assert issued["exchange_rate_locked"] is not None
    assert issued["total_foreign"] is not None


def test_duplicate_invoice_number_returns_409(client):
    payload = {
        "invoice_number": "INV-DUP-1",
        "customer_id": 10,
        "po_number": "PO-DUP-1",
        "base_currency": "USD",
        "foreign_currency": "CAD",
        "subtotal_base": 500.00,
        "issue_date": "2026-12-01",
        "due_date": "2026-12-15",
    }
    first = client.post("/api/v1/invoices", json=payload)
    assert first.status_code == 201

    second = client.post("/api/v1/invoices", json=payload)
    assert second.status_code == 409


def test_blank_po_number_is_rejected(client):
    payload = {
        "invoice_number": "INV-BAD-PO",
        "customer_id": 10,
        "po_number": "   ",
        "base_currency": "USD",
        "foreign_currency": "CAD",
        "subtotal_base": 500.00,
        "issue_date": "2026-12-01",
        "due_date": "2026-12-15",
    }
    resp = client.post("/api/v1/invoices", json=payload)
    assert resp.status_code in (400, 422)