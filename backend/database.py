# Connects SQLAlchemy to local SQLite file (ar_engine.db) and enables foreign keys.
import os

from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

# Override with the DATABASE_URL environment variable (the test suite points this at a throwaway DB).
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./ar_engine.db")

_in_memory = DATABASE_URL in ("sqlite://", "sqlite:///:memory:")
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    # An in-memory SQLite DB exists per connection, so share one connection.
    **({"poolclass": StaticPool} if _in_memory else {}),
)

# SQLite disables foreign key enforcement by default; enable it on every connection
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()