"""Loads demo invoices so every aging stage and exception path can be shown live.

Usage (from backend/):
    python seed_demo.py            # add demo data (skips invoices that already exist)
    python seed_demo.py --reset    # wipe ALL rows first, then add demo data

Due dates are relative to today, so running POST /api/v1/aging/run with no as_of_date
(or the "Run aging" button) produces one draft per stage.
"""
import argparse
from datetime import date, datetime, timedelta, timezone

from audit import record_audit_event
from auth import DEMO_USERS, ensure_demo_users
from database import Base, SessionLocal, engine
from fx_service import fx_service
from models import AuditLog, CandidateDraft, Invoice, NotificationDispatch, OutboxMessage

ACTOR = "seed_script"

# (invoice_number, customer_id, po_number, foreign_currency, subtotal, due_offset_days, final_state)
DEMO_INVOICES = [
    ("INV-DEMO-001", 101, "PO-2026-1001", "CAD", 1200.00, 7, "issued"),     # -7d reminder
    ("INV-DEMO-002", 102, "PO-2026-1002", "EUR", 860.50, 0, "issued"),      # due today
    ("INV-DEMO-003", 103, "PO-2026-1003", "CAD", 2400.00, -1, "issued"),    # +1d
    ("INV-DEMO-004", 104, "PO-2026-1004", "EUR", 515.25, -7, "issued"),     # +7d
    ("INV-DEMO-005", 105, "PO-2026-1005", "CAD", 3150.00, -14, "issued"),   # +14d
    ("INV-DEMO-006", 106, "PO-2026-1006", "EUR", 980.00, -30, "issued"),    # +30d
    ("INV-DEMO-007", 107, "PO-2026-1007", "CAD", 1750.00, -1, "paid"),      # paid -> skipped by aging
    ("INV-DEMO-008", 108, "PO-2026-1008", "EUR", 640.00, -7, "archived"),   # paid, then archived -> hidden, kept for audit
    ("INV-DEMO-009", 109, "PO-2026-1009", "CAD", 4200.00, 20, "draft"),     # not issued -> no locked rate yet
    ("INV-DEMO-010", 110, "PO-2026-1010", "CAD", 900.00, 3, "partial"),     # partially paid, not at a stage today
]


def reset(db) -> None:
    for model in (OutboxMessage, NotificationDispatch, CandidateDraft, AuditLog, Invoice):
        db.query(model).delete()
    db.commit()


def seed(db) -> int:
    today = date.today()
    created = 0
    for number, customer, po, ccy, subtotal, due_offset, final_state in DEMO_INVOICES:
        if db.query(Invoice.id).filter(Invoice.invoice_number == number).first():
            continue
        now = datetime.now(timezone.utc)
        due = today + timedelta(days=due_offset)
        invoice = Invoice(
            invoice_number=number,
            customer_id=customer,
            po_number=po,
            base_currency="USD",
            foreign_currency=ccy,
            subtotal_base=subtotal,
            balance_due=subtotal,
            issue_date=min(today, due - timedelta(days=30)),
            due_date=due,
            status="draft",
            aging_stage="current",
            created_at=now,
            updated_at=now,
        )
        db.add(invoice)
        db.flush()
        record_audit_event(
            db, actor_id=ACTOR, action_type="INVOICE_CREATED", target_entity="invoice",
            target_id=invoice.id, new_value={"invoice_number": number, "po_number": po, "seeded": True},
        )

        if final_state != "draft":
            fx_service.lock_rate_on_issue(db, invoice, actor_id=ACTOR)

        # FR-05: archived invoices must be fully paid first.
        if final_state in ("paid", "partial", "archived"):
            amount = round(subtotal / 2, 2) if final_state == "partial" else subtotal
            old = {"balance_due": float(invoice.balance_due), "status": invoice.status}
            invoice.balance_due = round(subtotal - amount, 2)
            invoice.status = "partially_paid" if final_state == "partial" else "paid"
            record_audit_event(
                db, actor_id=ACTOR, action_type="INVOICE_PAYMENT_RECORDED", target_entity="invoice",
                target_id=invoice.id, old_value=old,
                new_value={"payment_amount": amount, "balance_due": float(invoice.balance_due), "status": invoice.status},
            )

        if final_state == "archived":
            invoice.archived_at = now
            invoice.status = "archived"
            record_audit_event(
                db, actor_id=ACTOR, action_type="INVOICE_SOFT_DELETED", target_entity="invoice",
                target_id=invoice.id, new_value={"status": "archived", "archived_at": now.isoformat()},
            )
        created += 1

    db.commit()
    return created


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="delete all existing rows before seeding")
    args = parser.parse_args()

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if args.reset:
            reset(db)
            print("Cleared existing data.")
        created = seed(db)
        users = ensure_demo_users(db)
        print(f"Seeded {created} demo invoices (today = {date.today().isoformat()}).")
        print(f"Demo users: {', '.join(DEMO_USERS)} ({users} newly created; password from DEMO_USER_PASSWORD).")
    finally:
        db.close()


if __name__ == "__main__":
    main()
