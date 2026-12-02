"""Small helpers shared by test modules."""
from datetime import date, timedelta

AS_OF = date(2026, 12, 1)

_counter = {"n": 0}


def invoice_payload(**overrides) -> dict:
    _counter["n"] += 1
    payload = {
        "invoice_number": f"INV-T-{_counter['n']:04d}",
        "customer_id": 42,
        "po_number": f"PO-T-{_counter['n']:04d}",
        "base_currency": "USD",
        "foreign_currency": "CAD",
        "subtotal_base": 1000.00,
        "issue_date": (AS_OF - timedelta(days=30)).isoformat(),
        "due_date": (AS_OF + timedelta(days=7)).isoformat(),
    }
    payload.update(overrides)
    return payload


def create_issued_invoice(client, *, due_in_days: int = 7, **overrides) -> dict:
    """Creates and issues an invoice whose due date is `due_in_days` after AS_OF."""
    due = AS_OF + timedelta(days=due_in_days)
    overrides.setdefault("issue_date", (due - timedelta(days=30)).isoformat())
    payload = invoice_payload(due_date=due.isoformat(), **overrides)
    created = client.post("/api/v1/invoices", json=payload)
    assert created.status_code == 201, created.text
    issued = client.post(f"/api/v1/invoices/{created.json()['id']}/issue")
    assert issued.status_code == 200, issued.text
    return issued.json()


def run_aging(client, as_of: date = AS_OF) -> dict:
    resp = client.post("/api/v1/aging/run", json={"as_of_date": as_of.isoformat()})
    assert resp.status_code == 200, resp.text
    return resp.json()


def make_pending_draft(client, **overrides) -> tuple:
    """Returns (invoice, draft_id) for an issued invoice at the -7d stage."""
    invoice = create_issued_invoice(client, due_in_days=7, **overrides)
    result = run_aging(client)
    assert result["drafts_created"] == 1, result
    return invoice, result["draft_ids"][0]
