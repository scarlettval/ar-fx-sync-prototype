"""FR-03 (PO required), FR-05 (soft delete), NFR-02 (audit provenance), seed data."""
from audit import compute_sha256
from helpers import AS_OF, create_issued_invoice, invoice_payload, make_pending_draft


def test_due_date_before_issue_date_is_rejected(client):
    payload = invoice_payload(issue_date="2026-12-10", due_date="2026-12-01")
    assert client.post("/api/v1/invoices", json=payload).status_code == 422


def test_unpaid_invoice_cannot_be_archived(client, cfo_headers):
    """FR-05: archival requires balance = 0, so open receivables can't disappear."""
    invoice = create_issued_invoice(client, due_in_days=0)
    resp = client.delete(f"/api/v1/invoices/{invoice['id']}", headers=cfo_headers)
    assert resp.status_code == 409
    assert "outstanding balance of 1000.00" in resp.json()["detail"]

    # Partial payment is still not enough.
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 999.99})
    assert client.delete(f"/api/v1/invoices/{invoice['id']}", headers=cfo_headers).status_code == 409

    # Draft (never issued) invoices also carry a balance and are refused.
    draft = client.post("/api/v1/invoices", json=invoice_payload()).json()
    assert client.delete(f"/api/v1/invoices/{draft['id']}", headers=cfo_headers).status_code == 409

    still_listed = {i["id"] for i in client.get("/api/v1/invoices").json()}
    assert {invoice["id"], draft["id"]} <= still_listed
    actions = [l["action_type"] for l in client.get("/api/v1/audit-logs").json()]
    assert "INVOICE_SOFT_DELETED" not in actions


def test_soft_deleted_invoice_is_hidden_but_retained(client, cfo_headers):
    invoice = create_issued_invoice(client, due_in_days=0)
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1000.00})
    resp = client.delete(f"/api/v1/invoices/{invoice['id']}", headers=cfo_headers)
    assert resp.status_code == 200
    assert resp.json()["archived_at"] is not None
    assert resp.json()["status"] == "archived"

    assert client.get("/api/v1/invoices").json() == []
    archived = client.get("/api/v1/invoices", params={"include_archived": True}).json()
    assert [i["id"] for i in archived] == [invoice["id"]]
    assert client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1}).status_code == 409

    # Archiving twice is a harmless no-op.
    assert client.delete(f"/api/v1/invoices/{invoice['id']}", headers=cfo_headers).status_code == 200

    archive_log = next(l for l in client.get("/api/v1/audit-logs").json() if l["action_type"] == "INVOICE_SOFT_DELETED")
    assert archive_log["actor_id"] == "cfo"
    assert archive_log["target_id"] == invoice["id"]


def test_monthly_owed_counts_only_invoices_due_this_month(client):
    """FR-04: total = SUM(balance_due) of open invoices due in the as_of calendar month."""
    # AS_OF is 2026-12-01, so December 2026 is the reporting month.
    in_month = create_issued_invoice(client, due_in_days=14, subtotal_base=1000.00)      # Dec 15
    last_day = create_issued_invoice(client, due_in_days=30, subtotal_base=250.00)       # Dec 31
    partial = create_issued_invoice(client, due_in_days=0, subtotal_base=600.00)         # Dec 1
    client.post(f"/api/v1/invoices/{partial['id']}/pay", json={"amount": 100.00})        # 500 left
    create_issued_invoice(client, due_in_days=-1, subtotal_base=700.00)                  # Nov 30: excluded
    create_issued_invoice(client, due_in_days=31, subtotal_base=800.00)                  # Jan 1: excluded
    paid = create_issued_invoice(client, due_in_days=5, subtotal_base=900.00)            # paid: excluded
    client.post(f"/api/v1/invoices/{paid['id']}/pay", json={"amount": 900.00})
    client.post("/api/v1/invoices", json=invoice_payload(due_date="2026-12-20"))         # draft: excluded

    metric = client.get("/api/v1/metrics/monthly-owed", params={"as_of": AS_OF.isoformat()}).json()
    assert metric["month"] == "2026-12"
    assert metric["period_start"] == "2026-12-01"
    assert metric["period_end"] == "2026-12-31"
    assert metric["open_invoice_count"] == 3
    assert metric["total_balance_due_base"] == 1750.00  # 1000 + 250 + 500

    # Drill-down returns exactly the invoices behind the number, ordered by due date.
    rows = client.get("/api/v1/metrics/monthly-owed/invoices", params={"as_of": AS_OF.isoformat()}).json()
    assert [r["id"] for r in rows] == [partial["id"], in_month["id"], last_day["id"]]
    assert round(sum(r["balance_due"] for r in rows), 2) == metric["total_balance_due_base"]


def test_monthly_owed_respects_as_of_and_year_boundary(client):
    create_issued_invoice(client, due_in_days=31, subtotal_base=800.00)  # 2027-01-01
    december = client.get("/api/v1/metrics/monthly-owed", params={"as_of": "2026-12-31"}).json()
    january = client.get("/api/v1/metrics/monthly-owed", params={"as_of": "2027-01-15"}).json()
    assert december["total_balance_due_base"] == 0.0
    assert january["month"] == "2027-01"
    assert january["total_balance_due_base"] == 800.00


def test_every_state_change_is_audited_with_matching_hash(client):
    invoice, draft_id = make_pending_draft(client)
    client.post("/api/v1/workbench/approve-draft", json={"draft_id": draft_id})
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1000.00})

    logs = client.get("/api/v1/audit-logs").json()
    actions = {l["action_type"] for l in logs}
    assert {
        "INVOICE_CREATED", "INVOICE_FX_LOCKED", "CANDIDATE_DRAFT_CREATED",
        "DRAFT_APPROVED", "INVOICE_PAYMENT_RECORDED",
    } <= actions

    for log in logs:
        expected = compute_sha256({
            "actor_id": log["actor_id"],
            "action_type": log["action_type"],
            "target_entity": log["target_entity"],
            "target_id": log["target_id"],
            "old_value": log["old_value"],
            "new_value": log["new_value"],
        })
        assert log["source_hash"] == expected, log["action_type"]


def test_audit_log_has_no_write_endpoints(client):
    routes = {(r.path, m) for r in client.app.routes for m in getattr(r, "methods", set())}
    audit_methods = {m for path, m in routes if path.startswith("/api/v1/audit-logs")}
    assert audit_methods <= {"GET", "HEAD"}


def test_seed_script_produces_one_draft_per_stage(db_session):
    import seed_demo
    from aging_service import run_aging_evaluation
    from datetime import date

    assert seed_demo.seed(db_session) == len(seed_demo.DEMO_INVOICES)
    assert seed_demo.seed(db_session) == 0  # idempotent

    result = run_aging_evaluation(db_session, as_of_date=date.today())
    db_session.commit()
    assert result["drafts_created"] == 6


def test_api_timestamps_carry_utc_offset(client):
    """SQLite drops tzinfo; without re-attaching it, browsers show UTC as local time."""
    invoice = create_issued_invoice(client)
    log = client.get("/api/v1/audit-logs").json()[0]
    for value in (invoice["created_at"], invoice["updated_at"], log["event_timestamp"]):
        assert value.endswith("Z") or value.endswith("+00:00"), value
