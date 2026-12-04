"""Runtime configuration.

Settings come from environment variables. On import, this module also loads a `.env`
file from the repository root (if one exists), so you can copy `.env.example` to `.env`
and edit it instead of exporting variables in every terminal.

Precedence: real environment variables > `.env` file > defaults below.
Every adapter defaults to a deterministic local mock, so the prototype runs with zero
API keys and no `.env` at all.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = REPO_ROOT / ".env"


def load_env_file(path: Optional[Path] = None) -> Optional[Path]:
    """Loads KEY=value pairs from `path` (default: <repo>/.env) without overriding variables
    that are already set. Set CRIBO_SKIP_DOTENV=1 to skip (the test suite does this so a
    developer's personal .env can't change test results). Returns the file loaded, if any."""
    if os.getenv("CRIBO_SKIP_DOTENV", "").strip().lower() in {"1", "true", "yes"}:
        return None
    env_path = Path(path or os.getenv("ENV_FILE") or DEFAULT_ENV_FILE)
    if not env_path.is_file():
        return None
    load_dotenv(env_path, override=False)
    return env_path


LOADED_ENV_FILE = load_env_file()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: str) -> List[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    # Relative SQLite paths resolve against the directory uvicorn is started from.
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./ar_engine.db"))
    fx_provider: str = field(default_factory=lambda: os.getenv("FX_PROVIDER", "mock").lower())
    copilot_provider: str = field(default_factory=lambda: os.getenv("COPILOT_PROVIDER", "mock").lower())
    dispatch_provider: str = field(default_factory=lambda: os.getenv("DISPATCH_PROVIDER", "mock").lower())
    po_extraction_provider: str = field(
        default_factory=lambda: os.getenv("PO_EXTRACTION_PROVIDER", "mock").lower()
    )
    # Extraction results below this confidence are flagged needs_review for the human.
    po_confidence_threshold: float = field(
        default_factory=lambda: float(os.getenv("PO_CONFIDENCE_THRESHOLD", "0.8"))
    )
    cors_origins: List[str] = field(
        default_factory=lambda: _env_list("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    )
    # Demo-only endpoints (simulate FX outage, move mock rates). Turn off outside local demos.
    enable_demo_endpoints: bool = field(default_factory=lambda: _env_bool("ENABLE_DEMO_ENDPOINTS", True))
    # Password given to the demo users (account.manager, cfo) when they are first created.
    # Local demo value only; set your own before showing the app to anyone.
    demo_user_password: str = field(default_factory=lambda: os.getenv("DEMO_USER_PASSWORD", "demo-password"))
    session_hours: int = field(default_factory=lambda: int(os.getenv("SESSION_HOURS", "8")))


settings = Settings()
