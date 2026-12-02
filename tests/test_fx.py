"""FR-02 (rate locking, cache, variance) and NFR-05 (provider outage)."""
from datetime import timedelta

import pytest

from fx_service import fx_service
from helpers import create_issued_invoice, invoice_payload


def test_locked_rate_never_changes_after_market_moves(client):
    invoice = create_issued_invoice(client)
    assert invoice["exchange_rate_locked"] == pytest.approx(1.36)
    assert invoice["total_foreign"] == pytest.approx(1360.00)
    assert invoice["fx_locked_from_stale"] is False

    client.post("/api/v1/demo/fx-rate", json={"base_currency": "USD", "quote_currency": "CAD", "rate": 1.50})
    assert client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).json()["rate"] == 1.50

    # Re-issuing is a no-op and the stored invoice keeps 1.36.
    client.post(f"/api/v1/invoices/{invoice['id']}/issue")
    again = client.get(f"/api/v1/invoices/{invoice['id']}").json()
    assert again["exchange_rate_locked"] == pytest.approx(1.36)
    assert again["total_foreign"] == pytest.approx(1360.00)


def test_cache_serves_rate_within_ttl(client):
    first = client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).json()
    fx_service.provider.set_rate("USD", "CAD", 9.99)  # provider changes, cache does not
    second = client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).json()
    assert second["rate"] == first["rate"] == 1.36

    # After TTL expiry the new provider rate is fetched.
    fx_service._cache[("USD", "CAD")]["fetched_at"] -= timedelta(minutes=61)
    third = client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).json()
    assert third["rate"] == 9.99
    assert third["is_stale"] is False


def test_variance_reports_gain_and_loss(client):
    invoice = create_issued_invoice(client)  # 1000 USD locked at 1.36 -> 1360 CAD owed

    no_change = client.get(f"/api/v1/invoices/{invoice['id']}/fx-variance").json()
    assert no_change["unrealized_gain_loss_base"] == pytest.approx(0.0)

    # CAD weakens (1 USD buys 1.60 CAD): 1360 CAD is now worth 850 USD -> 150 USD loss.
    client.post("/api/v1/demo/fx-rate", json={"base_currency": "USD", "quote_currency": "CAD", "rate": 1.60})
    loss = client.get(f"/api/v1/invoices/{invoice['id']}/fx-variance").json()
    assert loss["outstanding_foreign"] == pytest.approx(1360.00)
    assert loss["outstanding_base_at_current"] == pytest.approx(850.00)
    assert loss["unrealized_gain_loss_base"] == pytest.approx(-150.00)
    assert loss["locked_rate"] == pytest.approx(1.36)  # still locked

    # CAD strengthens to 1.25: 1360 CAD = 1088 USD -> 88 USD gain.
    client.post("/api/v1/demo/fx-rate", json={"base_currency": "USD", "quote_currency": "CAD", "rate": 1.25})
    gain = client.get(f"/api/v1/invoices/{invoice['id']}/fx-variance").json()
    assert gain["unrealized_gain_loss_base"] == pytest.approx(88.00)


def test_variance_requires_issued_invoice(client):
    created = client.post("/api/v1/invoices", json=invoice_payload()).json()
    assert client.get(f"/api/v1/invoices/{created['id']}/fx-variance").status_code == 409


def test_fx_exposure_summarises_open_invoices(client):
    create_issued_invoice(client)
    create_issued_invoice(client, foreign_currency="EUR")
    paid = create_issued_invoice(client)
    client.post(f"/api/v1/invoices/{paid['id']}/pay", json={"amount": 1000.00})

    client.post("/api/v1/demo/fx-rate", json={"base_currency": "USD", "quote_currency": "CAD", "rate": 1.60})
    exposure = client.get("/api/v1/metrics/fx-exposure").json()
    assert exposure["invoice_count"] == 2
    assert exposure["total_unrealized_gain_loss_base"] == pytest.approx(-150.00)


def test_outage_with_cached_rate_falls_back_and_flags_stale(client):
    client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"})  # warm the cache
    client.post("/api/v1/demo/fx-outage", json={"enabled": True})

    rate = client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).json()
    assert rate == {"base_currency": "USD", "quote_currency": "CAD", "rate": 1.36, "is_stale": True}

    created = client.post("/api/v1/invoices", json=invoice_payload()).json()
    issued = client.post(f"/api/v1/invoices/{created['id']}/issue")
    assert issued.status_code == 200
    assert issued.json()["fx_locked_from_stale"] is True
    assert client.get("/api/v1/metrics/fx-exposure").json()["locked_from_stale_count"] == 1


def test_outage_without_cached_rate_returns_503_and_leaves_invoice_draft(client):
    client.post("/api/v1/demo/fx-outage", json={"enabled": True})
    created = client.post("/api/v1/invoices", json=invoice_payload()).json()

    issued = client.post(f"/api/v1/invoices/{created['id']}/issue")
    assert issued.status_code == 503
    after = client.get(f"/api/v1/invoices/{created['id']}").json()
    assert after["status"] == "draft"
    assert after["exchange_rate_locked"] is None

    assert client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "CAD"}).status_code == 503


def test_unsupported_pair_is_400(client):
    created = client.post("/api/v1/invoices", json=invoice_payload(foreign_currency="JPY")).json()
    assert client.post(f"/api/v1/invoices/{created['id']}/issue").status_code == 400
    assert client.get("/api/v1/fx/rate", params={"base": "USD", "quote": "JPY"}).status_code == 400
