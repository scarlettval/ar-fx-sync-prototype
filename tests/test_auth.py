"""NFR-01 "authenticated click-to-approve" and role separation (part of NFR-04)."""
from datetime import datetime, timedelta, timezone

import pytest

import auth
import main
from models import AuthSession, User
from conftest import login_headers
from helpers import create_issued_invoice, invoice_payload, make_pending_draft

PUBLIC_ROUTES = {("/health", "GET"), ("/api/v1/auth/login", "POST")}


def test_every_api_route_requires_sign_in(anon_client):
    checked = 0
    for route in main.app.routes:
        for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
            path = getattr(route, "path", "")
            if not path.startswith("/api/") or (path, method) in PUBLIC_ROUTES:
                continue
            url = path.replace("{invoice_id}", "1")
            resp = anon_client.request(method, url, json={})
            assert resp.status_code == 401, (method, path, resp.status_code)
            checked += 1
    assert checked >= 20


def test_login_me_logout_cycle(anon_client, client):
    resp = anon_client.post("/api/v1/auth/login", json={"username": "Account.Manager", "password": "test-password"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["role"] == "account_manager"
    assert "password" not in str(body["user"])
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    assert anon_client.get("/api/v1/auth/me", headers=headers).json()["username"] == "account.manager"
    assert anon_client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert anon_client.get("/api/v1/auth/me", headers=headers).status_code == 401


@pytest.mark.parametrize("username, password", [
    ("account.manager", "wrong-password"),
    ("nobody", "test-password"),
    ("cfo", ""),
])
def test_bad_credentials_are_rejected_with_same_message(anon_client, username, password):
    resp = anon_client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code in (401, 422)
    if resp.status_code == 401:
        assert resp.json()["detail"] == "Incorrect username or password."


def test_garbage_and_expired_tokens_are_rejected(client, db_session):
    assert client.get("/api/v1/invoices", headers={"Authorization": "Bearer not-a-token"}).status_code == 401

    db_session.query(AuthSession).update({"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)})
    db_session.commit()
    resp = client.get("/api/v1/invoices")
    assert resp.status_code == 401
    assert "expired" in resp.json()["detail"].lower()


def test_passwords_and_tokens_are_never_stored_in_plain_text(client, db_session):
    for user in db_session.query(User).all():
        assert user.password_hash.startswith("scrypt$")
        assert "test-password" not in user.password_hash
    token = client.headers["Authorization"].split()[1]
    stored = [s.token_hash for s in db_session.query(AuthSession).all()]
    assert token not in stored
    assert len(stored[0]) == 64  # sha256 hex


def test_audit_actor_comes_from_session_not_request_body(client):
    """A caller can no longer claim to be someone else via actor_id."""
    _, draft_id = make_pending_draft(client)
    resp = client.post(
        "/api/v1/workbench/approve-draft",
        json={"draft_id": draft_id, "actor_id": "cfo"},  # ignored
    )
    assert resp.status_code == 200
    log = next(l for l in client.get("/api/v1/audit-logs").json() if l["action_type"] == "DRAFT_APPROVED")
    assert log["actor_id"] == "account.manager"


def test_cfo_cannot_approve_or_create_and_account_manager_cannot_archive(client, cfo_headers):
    invoice, draft_id = make_pending_draft(client)

    approve = client.post("/api/v1/workbench/approve-draft", json={"draft_id": draft_id}, headers=cfo_headers)
    assert approve.status_code == 403
    assert "account manager" in approve.json()["detail"]
    assert client.post("/api/v1/invoices", json=invoice_payload(), headers=cfo_headers).status_code == 403
    assert client.post("/api/v1/aging/run", json={}, headers=cfo_headers).status_code == 403

    client.post(f"/api/v1/invoices/{invoice['id']}/pay", json={"amount": 1000.00})
    assert client.delete(f"/api/v1/invoices/{invoice['id']}").status_code == 403  # account manager
    assert client.delete(f"/api/v1/invoices/{invoice['id']}", headers=cfo_headers).status_code == 200


def test_both_roles_can_read_dashboard_data(client, cfo_headers):
    create_issued_invoice(client)
    for path in ("/api/v1/invoices", "/api/v1/metrics/monthly-owed", "/api/v1/metrics/fx-exposure",
                 "/api/v1/audit-logs", "/api/v1/outbox", "/api/v1/workbench/drafts"):
        assert client.get(path).status_code == 200, path
        assert client.get(path, headers=cfo_headers).status_code == 200, path


def test_login_is_audited(client):
    logins = [l for l in client.get("/api/v1/audit-logs").json() if l["action_type"] == "USER_LOGIN"]
    assert logins and logins[0]["actor_id"] == "account.manager"


def test_ensure_demo_users_is_idempotent(db_session):
    first = auth.ensure_demo_users(db_session)
    second = auth.ensure_demo_users(db_session)
    assert first == len(auth.DEMO_USERS)
    assert second == 0
