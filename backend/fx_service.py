from datetime import datetime, timedelta, timezone
from email.mime import base
from typing import Dict, Optional, Protocol, Tuple
from sqlalchemy.orm import Session
from audit import record_audit_event
from models import Invoice

CACHE_TTL_MINUTES = 60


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

    def set_rate(self, base_currency: str, quote_currency: str, rate: float) -> None:
        self._rates[(base_currency.upper(), quote_currency.upper())] = rate

    def get_spot_rate(self, base_currency: str, quote_currency: str) -> float:
        b = base_currency.upper()
        q = quote_currency.upper()
        if b == q:
            return 1.0
        if (b, q) not in self._rates:
            raise ValueError(f"Unsupported FX pair: {b} -> {q}")
        return self._rates[(b, q)]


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
            self._cache[key] = {
                "rate": fresh_rate,
                "fetched_at": now,
                "is_stale": False,
            }
            return fresh_rate, False
        except Exception:
            if cached is not None:
                cached["is_stale"] = True
                return cached["rate"], True
            raise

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


fx_service = FxService()