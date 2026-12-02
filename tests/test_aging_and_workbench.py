def test_aging_minus_7d_draft_creation_dedup_and_approval_409(client):
    create_resp = client.post(
        "/api/v1/invoices",
        json={
            "invoice_number": "INV-AGE-7D",
            "customer_id": 42,
            "po_number": "PO-AGE-7D",
            "base_currency": "USD",
            "foreign_currency": "CAD",
            "subtotal_base": 1000.00,
            "issue_date": "2026-12-01",
            "due_date": "2026-12-08",
        },
    )
    assert create_resp.status_code == 201
    invoice_id = create_resp.json()["id"]

    issue_resp = client.post(f"/api/v1/invoices/{invoice_id}/issue")
    assert issue_resp.status_code == 200

    first_run = client.post(
        "/api/v1/aging/run",
        json={"as_of_date": "2026-12-01", "actor_id": "aging_engine"},
    )
    assert first_run.status_code == 200
    run_data = first_run.json()
    assert run_data["drafts_created"] == 1
    assert run_data["duplicates_skipped"] == 0
    draft_id = run_data["draft_ids"][0]

    second_run = client.post(
        "/api/v1/aging/run",
        json={"as_of_date": "2026-12-01", "actor_id": "aging_engine"},
    )
    assert second_run.status_code == 200
    assert second_run.json()["drafts_created"] == 0
    assert second_run.json()["duplicates_skipped"] == 1

    approve_once = client.post(
        "/api/v1/workbench/approve-draft",
        json={"draft_id": draft_id, "actor_id": "ar_manager"},
    )
    assert approve_once.status_code == 200

    approve_twice = client.post(
        "/api/v1/workbench/approve-draft",
        json={"draft_id": draft_id, "actor_id": "ar_manager"},
    )
    assert approve_twice.status_code == 409