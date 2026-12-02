"""Shared pytest fixtures for the AR & FX Sync backend.

Every test gets:
  * a brand-new in-memory SQLite database (nothing touches backend/ar_engine.db),
  * a cleared FX cache with the default mock rates,
  * cleared per-invoice aging locks,
  * the demo users, with `client` signed in as the Account Manager,
so tests never depend on each other's data or run order.
"""
import os

# Must be set before any backend module is imported: database.py reads it at import
# time and main.py calls create_all() on import. This keeps the real DB file untouched.
# Ignore any developer .env so personal settings can't change test results.
os.environ["AR_FX_SKIP_DOTENV"] = "1"
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("DEMO_USER_PASSWORD", "test-password")

DEMO_PASSWORD = os.environ["DEMO_USER_PASSWORD"]

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import aging_service
import auth
import main
from copilot import MockDraftCopilotService
from database import Base, get_db
from fx_service import MockFxProvider, fx_service

# Cheap scrypt cost for tests only; production hashes keep SCRYPT_N = 2**14.
auth.SCRYPT_N = 2**8


def login_headers(client, username: str, password: str = DEMO_PASSWORD) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture()
def db_engine():
    # StaticPool keeps a single connection so the in-memory DB survives across sessions.
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture()
def db_session(db_engine):
    """Direct DB session for tests that need to inspect or seed rows."""
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=db_engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(autouse=True)
def reset_in_memory_state():
    """Reset module-level singletons (FX cache/provider, copilot, aging locks) between tests."""
    fx_service.provider = MockFxProvider()
    fx_service._cache.clear()
    aging_service.copilot_service = MockDraftCopilotService()
    aging_service._invoice_locks.clear()
    yield
    fx_service._cache.clear()
    aging_service._invoice_locks.clear()


@pytest.fixture()
def client(db_engine):
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=db_engine)

    def _override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = _override_get_db
    seed_session = TestingSession()
    auth.ensure_demo_users(seed_session)
    seed_session.close()

    with TestClient(main.app) as test_client:
        # Most tests act as the Account Manager, who owns invoices and draft approval.
        test_client.headers.update(login_headers(test_client, "account.manager"))
        yield test_client
    main.app.dependency_overrides.clear()


@pytest.fixture()
def cfo_headers(client):
    """Authorization header for the CFO (archival is CFO-only)."""
    return login_headers(client, "cfo")


@pytest.fixture()
def anon_client(client):
    """A client with no session, sharing the same test database."""
    with TestClient(main.app) as anonymous:
        yield anonymous
