"""FX synchronization service (FR-02, NFR-05).

* 60-minute TTL cache per currency pair.
* If the provider is down, the last cached rate is returned and flagged `is_stale`.
  With no cached rate at all, FxUnavailableError is raised (API returns 503).
* `lock_rate_on_issue` freezes exchange_rate_locked / total_foreign permanently.
* `calculate_unrealized_variance` compares the locked rate to today's rate for
  internal gain/loss reporting only; it never changes the invoice.

Providers: MockFxProvider (default, fixed rates you can move from Demo Controls) or
FrankfurterFxProvider (FX_PROVIDER=frankfurter): free European Central Bank reference
rates, no API key, published once per working day.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Protocol, Tuple

import httpx
from sqlalchemy.orm import Session

from audit import record_audit_event
from config import settings
from models import Invoice

CACHE_TTL_MINUTES = 60


class UnsupportedPairError(ValueError):
    """The provider does not quote this currency pair (client error -> 400)."""


class FxProviderError(RuntimeError):
    """The provider could not be reached (transient outage)."""


class FxUnavailableError(RuntimeError):
    """Provider is down and there is no cached rate to fall back on (-> 503)."""


class FxProvider(Protocol):
    def get_spot_rate(self, base_currency: str, quote_currency: str) -> float:
        ...


class MockFxProvider:
    """Deterministic FX rates for local development and grading demos."""

    def __init__(self, rates: Optional[Dict[Tuple[str, str], float]] = None) -> None:
        self._rates: Dict[Tuple[str, str], float] = rates or {
            ("USD", "USD"): 1.0,
            ("USD", "CAD"): 1.36,
            ("USD", "EUR"): 0.92,
            ("CAD", "USD"): round(1.0 / 1.36, 6),
            ("EUR", "USD"): round(1.0 / 0.92, 6),
        }
        # Demo/test hook to simulate a provider outage (NFR-05).
        self.fail = False

    def set_rate(self, base_currency: str, quote_currency: str, rate: float) -> None:
        self._rates[(base_currency.upper(), quote_currency.upper())] = rate

    def get_spot_rate(self, base_currency: str, quote_currency: str) -> float:
        if self.fail:
            raise FxProviderError("Mock FX provider is configured to fail.")
        b = base_currency.upper()
        q = quote_currency.upper()
        if b == q:
            return 1.0
        if (b, q) not in self._rates:
            raise UnsupportedPairError(f"Unsupported FX pair: {b} -> {q}")
        return self._rates[(b, q)]


class FrankfurterFxProvider:
    """ECB reference rates from the Frankfurter API (https://frankfurter.dev). Read-only, no key."""

    DEFAULT_URL = "https://api.frankfurter.dev/v1/latest"

    def __init__(self, url: str = DEFAULT_URL, timeout: float = 5.0, client: Optional[httpx.Client] = None) -> None:
        self.url = url
        self.client = client or httpx.Client(timeout=timeout)
        # Demo hook to simulate an outage without touching the network (NFR-05).
        self.fail = False

    def get_spot_rate(self, base_currency: str, quote_currency: str) -> float:
        if self.fail:
            raise FxProviderError("FX provider outage simulated.")
        b = base_currency.upper()
        q = quote_currency.upper()
        if b == q:
            return 1.0
        try:
            response = self.client.get(self.url, params={"base": b, "symbols": q})
        except httpx.HTTPError as exc:
            raise FxProviderError(f"Frankfurter unreachable: {exc}") from exc
        if response.status_code in (404, 422):
            raise UnsupportedPairError(f"Unsupported FX pair: {b} -> {q}")
        if response.status_code != 200:
            raise FxProviderError(f"Frankfurter returned HTTP {response.status_code}")
        try:
            rate = float(response.json()["rates"][q])
        except (ValueError, KeyError, TypeError) as exc:
            raise UnsupportedPairError(f"Unsupported FX pair: {b} -> {q}") from exc
        if rate <= 0:
            raise FxProviderError(f"Frankfurter returned a non-positive rate for {b} -> {q}")
        return rate


def build_fx_provider(provider: str) -> FxProvider:
    if provider == "mock":
        return MockFxProvider()
    if provider == "frankfurter":
        return FrankfurterFxProvider()
    raise ValueError("Unsupported FX_PROVIDER value (not shown, in case a key was pasted there). Use 'mock' or 'frankfurter'.")


@dataclass(frozen=True)
class FxVariance:
    locked_rate: float
    current_rate: float
    current_rate_is_stale: bool
    outstanding_foreign: float
    outstanding_base_at_lock: float
    outstanding_base_at_current: float
    unrealized_gain_loss_base: float
    rate_change_pct: float


class FxService:
    def __init__(
        self,
        provider: Optional[FxProvider] = None,
        ttl_minutes: int = CACHE_TTL_MINUTES,
    ) -> None:
        self.provider: FxProvider = provider or MockFxProvider()
        self.ttl = timedelta(minutes=ttl_minutes)
        # Cache structure: (base, quote) -> {"rate": float, "fetched_at": datetime, "is_stale": bool}
        self._cache: Dict[Tuple[str, str], dict] = {}

    def force_stale(self, base_currency: str, quote_currency: str) -> None:
        key = (base_currency.upper(), quote_currency.upper())
        if key in self._cache:
            self._cache[key]["is_stale"] = True
            self._cache[key]["fetched_at"] = datetime.now(timezone.utc) - self.ttl - timedelta(minutes=1)

    def get_rate(
        self,
        base_currency: str = "USD",
        quote_currency: str = "USD",
        *,
        force_refresh: bool = False,
    ) -> Tuple[float, bool]:
        """Returns (rate, is_stale) using a 60-minute cache with stale fallback."""
        b = base_currency.upper()
        q = quote_currency.upper()
        key = (b, q)
        now = datetime.now(timezone.utc)

        cached = self._cache.get(key)
        if cached and not force_refresh:
            age = now - cached["fetched_at"]
            if age < self.ttl and not cached.get("is_stale", False):
                return cached["rate"], False

        try:
            fresh_rate = self.provider.get_spot_rate(b, q)
        except UnsupportedPairError:
            raise
        except Exception as exc:
            if cached is not None:
                cached["is_stale"] = True
                return cached["rate"], True
            raise FxUnavailableError(
                f"FX provider unavailable and no cached rate for {b} -> {q}."
            ) from exc

        self._cache[key] = {"rate": fresh_rate, "fetched_at": now, "is_stale": False}
        return fresh_rate, False

    def lock_rate_on_issue(
        self,
        db: Session,
        invoice: Invoice,
        *,
        actor_id: str = "system",
        force_refresh: bool = False,
    ) -> Invoice:
        """Freezes exchange_rate_locked and total_foreign when an invoice is issued."""
        if invoice.exchange_rate_locked is not None:
            return invoice

        base = (invoice.base_currency or "USD").upper()
        quote = (invoice.foreign_currency or base).upper()
        rate, is_stale = self.get_rate(base, quote, force_refresh=force_refresh)
        old_state = {
            "status": invoice.status,
            "exchange_rate_locked": invoice.exchange_rate_locked,
            "total_foreign": invoice.total_foreign,
        }

        invoice.exchange_rate_locked = rate
        invoice.total_foreign = round(float(invoice.subtotal_base) * float(rate), 2)
        invoice.fx_locked_from_stale = is_stale
        invoice.status = "issued"
        invoice.updated_at = datetime.now(timezone.utc)

        record_audit_event(
            db,
            actor_id=actor_id,
            action_type="INVOICE_FX_LOCKED",
            target_entity="invoice",
            target_id=invoice.id,
            old_value=old_state,
            new_value={
                "status": invoice.status,
                "exchange_rate_locked": invoice.exchange_rate_locked,
                "total_foreign": invoice.total_foreign,
                "fx_is_stale": is_stale,
            },
        )
        return invoice

    def calculate_unrealized_variance(self, invoice: Invoice) -> FxVariance:
        """Gain/loss in base currency on the outstanding balance if it were settled at today's rate.

        The customer owes a fixed foreign amount (balance_due * locked_rate). Converting that
        back at the current rate shows what it is worth today. Positive = gain, negative = loss.
        """
        if invoice.exchange_rate_locked is None:
            raise ValueError("Invoice has no locked FX rate yet (issue it first).")

        base = (invoice.base_currency or "USD").upper()
        quote = (invoice.foreign_currency or base).upper()
        locked = float(invoice.exchange_rate_locked)
        current, is_stale = self.get_rate(base, quote)

        outstanding_base_at_lock = float(invoice.balance_due)
        outstanding_foreign = round(outstanding_base_at_lock * locked, 2)
        outstanding_base_at_current = round(outstanding_foreign / current, 2) if current else 0.0
        return FxVariance(
            locked_rate=locked,
            current_rate=current,
            current_rate_is_stale=is_stale,
            outstanding_foreign=outstanding_foreign,
            outstanding_base_at_lock=round(outstanding_base_at_lock, 2),
            outstanding_base_at_current=outstanding_base_at_current,
            unrealized_gain_loss_base=round(outstanding_base_at_current - outstanding_base_at_lock, 2),
            rate_change_pct=round((current - locked) / locked * 100, 4) if locked else 0.0,
        )


fx_service = FxService(build_fx_provider(settings.fx_provider))
