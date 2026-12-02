"""FR-01: multi-stage notification engine with deduplication, and NFR-05 copilot failure."""
from datetime import timedelta

import pytest

import aging_service
from aging_service import run_aging_evaluation
from models import CandidateDraft, NotificationDispatch
from helpers import AS_OF, create_issued_invoice, invoice_payload, run_aging


@pytest.mark.parametrize(
    "due_in_days, expected_stage",
    [(7, "-7d"), (0, "due"), (-1, "+1d"), (-7, "+7d"), (-14, "+14d"), (-30, "+30d")],
)
def test_each_stage_fires_on_its_exact_offset(client, due_in_days, expected_stage):
    invoice = create_issued_invoice(client, due_in_days=due_in_days)
    result = run_aging(client)

    assert result["drafts_created"] == 1
    draft = client.get("/api/v1/workbench/drafts").json()[0]
    assert draft["aging_stage"] == expected_stage
    assert draft["invoice_id"] == invoice["id"]
    assert draft["status"] == "pending_review"
    assert invoice["po_number"] in draft["email_subject"]  # FR-03 traceability in the notice


@pytest.mark.parametrize("due_in_days", [8, 6, 1, -2, -8, -29, -31])
def test_no_draft_between_stages(client, due_in_days):
    create_issued_invoice(client, due_in_days=due_in_days)
    result = run_aging(client)
    assert result["invoices_evaluated"] == 1
    assert result["drafts_created"] == 0


def test_rerun_same_day_skips_duplicates(client):
    create_issued_invoice(client, due_in_days=0)
    first = run_aging(client)
    second = run_aging(client)
    assert first["drafts_created"] == 1
    assert second["drafts_created"] == 0
    assert second["duplicates_skipped"] == 1
    assert len(client.get("/api/v1/workbench/drafts").json()) == 1


def test_invoice_progresses_through_successive_stages(client):
    create_issued_invoice(client, due_in_days=7)
    stages = []
    for offset in (0, 7, 8, 14, 21, 37):  # as_of dates matching -7d, due, +1d, +7d, +14d, +30d
        result = run_aging(client, AS_OF + timedelta(days=offset))
        assert result["drafts_created"] == 1
    for draft in client.get("/api/v1/workbench/drafts").json():
        stages.append(draft["aging_stage"])
    assert stages == ["-7d", "due", "+1d", "+7d", "+14d", "+30d"]


def test_paid_draft_and_archived_invoices_are_skipped(client, cfo_headers):
    paid = create_issued_invoice(client, due_in_days=0)
    client.post(f"/api/v1/invoices/{paid['id']}/pay", json={"amount": 1000.00})

    archived = create_issued_invoice(client, due_in_days=0)
    client.post(f"/api/v1/invoices/{archived['id']}/pay", json={"amount": 1000.00})
    assert client.delete(f"/api/v1/invoices/{archived['id']}", headers=cfo_headers).status_code == 200

    unissued = client.post("/api/v1/invoices", json=invoice_payload(due_date=AS_OF.isoformat()))
    assert unissued.status_code == 201

    result = run_aging(client)
    assert result["invoices_evaluated"] == 0
    assert result["drafts_created"] == 0


def test_partially_paid_invoice_still_ages(client):
    invoice = create_issued_invoice(client, due_in_days=-1)
    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 400.00})
    result = run_aging(client)
    assert result["drafts_created"] == 1
    body = client.get("/api/v1/workbench/drafts").json()[0]["email_body"]
    # Outstanding 600 USD at the locked 1.36 rate = 816.00 CAD, not the original 1360.00.
    assert "816.00 CAD" in body


def test_concurrent_claim_only_rolls_back_that_invoice(db_session):
    """If another run claims a stage between our check and insert, earlier drafts survive."""
    from fx_service import fx_service
    from models import Invoice
    from copilot import MockDraftCopilotService

    invoices = []
    for n in range(2):
        inv = Invoice(
            invoice_number=f"INV-RACE-{n}", customer_id=1, po_number=f"PO-RACE-{n}",
            base_currency="USD", foreign_currency="CAD", subtotal_base=100, balance_due=100,
            issue_date=AS_OF - timedelta(days=30), due_date=AS_OF, status="draft",
        )
        db_session.add(inv)
        db_session.flush()
        fx_service.lock_rate_on_issue(db_session, inv)
        invoices.append(inv)
    db_session.commit()

    class RacingCopilot(MockDraftCopilotService):
        def generate_notice(self, invoice, stage_key):
            if invoice.id == invoices[1].id:
                # Simulate a parallel run claiming this stage first.
                db_session.add(NotificationDispatch(invoice_id=invoice.id, aging_stage=stage_key))
                db_session.flush()
            return super().generate_notice(invoice, stage_key)

    result = run_aging_evaluation(db_session, as_of_date=AS_OF, copilot=RacingCopilot())
    db_session.commit()

    assert result["drafts_created"] == 1
    assert result["duplicates_skipped"] == 1
    drafts = db_session.query(CandidateDraft).all()
    assert [d.invoice_id for d in drafts] == [invoices[0].id]


def test_copilot_outage_creates_no_draft_and_retries_later(client):
    invoice = create_issued_invoice(client, due_in_days=0)

    aging_service.copilot_service.fail = True
    failed = run_aging(client)
    assert failed["drafts_created"] == 0
    assert failed["generation_failures"] == 1
    assert failed["failed_invoice_ids"] == [invoice["id"]]
    logs = client.get("/api/v1/audit-logs").json()
    assert any(log["action_type"] == "CANDIDATE_DRAFT_FAILED" for log in logs)

    # Stage was NOT claimed, so once the copilot recovers the next run drafts it.
    aging_service.copilot_service.fail = False
    recovered = run_aging(client)
    assert recovered["drafts_created"] == 1
