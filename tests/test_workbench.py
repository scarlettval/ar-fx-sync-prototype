"""NFR-01: retained human authority over every outbound notice."""
from helpers import make_pending_draft

VALID_REASON = "Customer called; balance confirmed unchanged."


def _approve(client, draft_id, **extra):
    return client.post("/api/v1/workbench/approve-draft", json={"draft_id": draft_id, "actor_id": "ar_manager", **extra})


def test_nothing_is_queued_before_human_approval(client):
    make_pending_draft(client)
    assert client.get("/api/v1/outbox").json() == []


def test_approval_queues_exactly_one_outbox_message(client):
    invoice, draft_id = make_pending_draft(client)
    resp = _approve(client, draft_id)
    assert resp.status_code == 200
    body = resp.json()
    assert body["draft_status"] == "approved"
    assert body["was_edited"] is False

    outbox = client.get("/api/v1/outbox").json()
    assert len(outbox) == 1
    assert outbox[0]["id"] == body["outbox_message_id"]
    assert outbox[0]["invoice_id"] == invoice["id"]
    assert outbox[0]["status"] == "queued"
    assert outbox[0]["channel"] == "mock_outbox"


def test_reviewer_edits_are_sent_and_audited(client):
    _, draft_id = make_pending_draft(client)
    resp = _approve(client, draft_id, edited_subject="Friendly heads-up", edited_body="Hi, a quick reminder.")
    assert resp.status_code == 200
    assert resp.json()["was_edited"] is True

    message = client.get("/api/v1/outbox").json()[0]
    assert message["email_subject"] == "Friendly heads-up"
    assert message["email_body"] == "Hi, a quick reminder."

    approval_log = next(l for l in client.get("/api/v1/audit-logs").json() if l["action_type"] == "DRAFT_APPROVED")
    assert approval_log["new_value"]["was_edited"] is True
    assert approval_log["old_value"]["email_subject"] != "Friendly heads-up"


def test_second_approval_is_409(client):
    _, draft_id = make_pending_draft(client)
    assert _approve(client, draft_id).status_code == 200
    assert _approve(client, draft_id).status_code == 409
    assert len(client.get("/api/v1/outbox").json()) == 1


def test_paid_invoice_blocks_approval_even_with_override(client):
    invoice, draft_id = make_pending_draft(client)
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1000.00})
    resp = _approve(client, draft_id, override_reason=VALID_REASON)
    assert resp.status_code == 409
    assert "paid" in resp.json()["detail"]
    assert client.get("/api/v1/outbox").json() == []


def test_stale_draft_blocked_without_override(client):
    invoice, draft_id = make_pending_draft(client)
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 100.00})  # invoice changes after draft
    resp = _approve(client, draft_id)
    assert resp.status_code == 409
    assert "changed after draft" in resp.json()["detail"]


def test_stale_draft_allowed_with_real_override_reason(client):
    invoice, draft_id = make_pending_draft(client)
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 100.00})
    resp = _approve(client, draft_id, override_reason=VALID_REASON)
    assert resp.status_code == 200
    log = next(l for l in client.get("/api/v1/audit-logs").json() if l["action_type"] == "DRAFT_APPROVED")
    assert log["new_value"]["override_reason"] == VALID_REASON


def test_placeholder_override_reason_is_rejected(client):
    """Swagger's default 'string' used to bypass the stale-draft guard."""
    invoice, draft_id = make_pending_draft(client)
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 100.00})
    for placeholder in ("string", "   ", "ok", "short"):
        resp = _approve(client, draft_id, override_reason=placeholder)
        assert resp.status_code == 422, placeholder


def test_archived_invoice_blocks_approval(client):
    invoice, draft_id = make_pending_draft(client)
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1000.00})
    assert client.delete(f"/api/v1/invoices/{invoice['id']}").status_code == 200
    resp = _approve(client, draft_id, override_reason=VALID_REASON)
    assert resp.status_code == 409
    assert "archived" in resp.json()["detail"]


def test_reject_requires_real_reason_and_is_final(client):
    _, draft_id = make_pending_draft(client)

    missing = client.post("/api/v1/workbench/reject-draft", json={"draft_id": draft_id})
    assert missing.status_code == 422
    placeholder = client.post("/api/v1/workbench/reject-draft", json={"draft_id": draft_id, "reason": "string"})
    assert placeholder.status_code == 422

    rejected = client.post(
        "/api/v1/workbench/reject-draft",
        json={"draft_id": draft_id, "actor_id": "ar_manager", "reason": "Customer already sent remittance advice."},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    assert _approve(client, draft_id).status_code == 409
    assert client.get("/api/v1/outbox").json() == []
    assert client.get("/api/v1/workbench/drafts", params={"draft_status": "rejected"}).json()[0]["id"] == draft_id


def test_unknown_draft_is_404(client):
    assert _approve(client, 9999).status_code == 404
