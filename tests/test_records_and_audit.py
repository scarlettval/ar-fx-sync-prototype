"""FR-03 (PO required), FR-05 (soft delete), NFR-02 (audit provenance), seed data."""
from audit import compute_sha256
from helpers import AS_OF, create_issued_invoice, invoice_payload, make_pending_draft


def test_due_date_before_issue_date_is_rejected(client):
    payload = invoice_payload(issue_date="2026-12-10", due_date="2026-12-01")
    assert client.post("/api/v1/invoices", json=payload).status_code == 422


def test_soft_deleted_invoice_is_hidden_but_retained(client):
    invoice = create_issued_invoice(client, due_in_days=0)
    resp = client.delete(f"/api/v1/invoices/{invoice['id']}")
    assert resp.status_code == 200
    assert resp.json()["archived_at"] is not None

    assert client.get("/api/v1/invoices").json() == []
    archived = client.get("/api/v1/invoices", params={"include_archived": True}).json()
    assert [i["id"] for i in archived] == [invoice["id"]]
    assert client.get("/api/v1/metrics/monthly-owed").json()["open_invoice_count"] == 0
    assert client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1}).status_code == 409

    actions = [l["action_type"] for l in client.get("/api/v1/audit-logs").json() if l["target_id"] == invoice["id"]]
    assert "INVOICE_SOFT_DELETED" in actions


def test_every_state_change_is_audited_with_matching_hash(client):
    invoice, draft_id = make_pending_draft(client)
    client.post("/api/v1/workbench/approve-draft", json={"draft_id": draft_id, "actor_id": "ar_manager"})
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1000.00, "actor_id": "ar_clerk"})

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
