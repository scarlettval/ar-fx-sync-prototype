"""Shared pytest fixtures for the AR & FX Sync backend.

Every test gets:
  * a brand-new in-memory SQLite database (nothing touches backend/ar_engine.db),
  * a cleared FX cache with the default mock rates,
  * cleared per-invoice aging locks,
so tests never depend on each other's data or run order.
"""
import os

# Must be set before any backend module is imported: database.py reads it at import
# time and main.py calls create_all() on import. This keeps the real DB file untouched.
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import aging_service
import main
from copilot import MockDraftCopilotService
from database import Base, get_db
from fx_service import MockFxProvider, fx_service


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
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()
