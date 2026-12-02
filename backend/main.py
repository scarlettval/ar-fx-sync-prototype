from fastapi import FastAPI
from database import Base, engine
import models  # Ensures all 4 models are registered before create_all()

# Creates all tables for model classes in the database if they don't exist, that AQLAlchemy alreadt knows about. 
# It will not automatically alter an existing table if you later add a new column or change a constraint in models.py—for schema changes on an existing SQLite file, 
# you either delete ar_engine.db and recreate it (fine during local prototype development) or run a schema migration.
Base.metadata.create_all(bind=engine)

app = FastAPI(title="AR & FX Synchronization Engine")

@app.get("/health")
def health():
    return {"status": "ok"}