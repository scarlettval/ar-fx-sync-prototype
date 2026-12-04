"""Demo authentication and role checks (NFR-01, part of NFR-04).

* Passwords are hashed with scrypt (Python standard library) and a per-user salt.
* Login returns a random bearer token. Only its SHA-256 is stored, and it expires.
* Every write endpoint takes the actor from the token, so the audit log records a
  verified user instead of a self-reported `actor_id`.

This is deliberately small: no sign-up, password reset or MFA. A production deployment
would replace `get_current_user` with the client's SSO (OIDC) while keeping the same
role checks.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from config import settings
from database import get_db
from models import AuthSession, User

ROLE_ACCOUNT_MANAGER = "account_manager"
ROLE_CFO = "cfo"

# username -> (display name, role). Passwords come from DEMO_USER_PASSWORD.
DEMO_USERS = {
    "account.manager": ("Alex Rivera", ROLE_ACCOUNT_MANAGER),
    "cfo": ("Jordan Lee", ROLE_CFO),
}

# scrypt cost. Stored inside each hash, so it can be raised later without breaking old hashes
# (the test suite lowers it for speed).
SCRYPT_N = 2**14
_SCRYPT_R, _SCRYPT_P = 8, 1
_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    return f"scrypt${SCRYPT_N}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, salt_hex, digest_hex = stored.split("$")
        n = int(n)
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=n, r=_SCRYPT_R, p=_SCRYPT_P)
    return hmac.compare_digest(digest.hex(), digest_hex)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ensure_demo_users(db: Session) -> int:
    """Creates any missing demo users and keeps existing demo users' display names current.
    Returns how many were added. Passwords of existing users are never changed."""
    added = 0
    for username, (display_name, role) in DEMO_USERS.items():
        existing = db.query(User).filter(User.username == username).first()
        if existing:
            if existing.display_name != display_name:
                existing.display_name = display_name
            continue
        db.add(User(
            username=username,
            display_name=display_name,
            role=role,
            password_hash=hash_password(settings.demo_user_password),
        ))
        added += 1
    db.commit()
    return added


def authenticate(db: Session, username: str, password: str) -> Optional[User]:
    user = db.query(User).filter(User.username == username.strip().lower()).first()
    if user is None:
        # Spend the same time hashing so response time doesn't reveal valid usernames.
        verify_password(password, hash_password("timing-equaliser"))
        return None
    return user if verify_password(password, user.password_hash) else None


def create_session(db: Session, user: User) -> tuple:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.session_hours)
    db.add(AuthSession(token_hash=_token_hash(token), user_id=user.id, expires_at=expires_at))
    return token, expires_at


def revoke_session(db: Session, token: str) -> None:
    db.query(AuthSession).filter(AuthSession.token_hash == _token_hash(token)).delete()


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise _unauthorized("Not signed in.")
    session = (
        db.query(AuthSession)
        .filter(AuthSession.token_hash == _token_hash(credentials.credentials))
        .first()
    )
    if session is None:
        raise _unauthorized("Invalid or expired session. Please sign in again.")
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        db.delete(session)
        db.commit()
        raise _unauthorized("Session expired. Please sign in again.")
    user = db.query(User).filter(User.id == session.user_id).first()
    if user is None:
        raise _unauthorized("User no longer exists.")
    return user


def require_role(*roles: str) -> Callable:
    """Dependency: the signed-in user must hold one of `roles`, otherwise 403."""

    def _check(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            allowed = " or ".join(r.replace("_", " ") for r in roles)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This action requires the {allowed} role; you are signed in as {user.role.replace('_', ' ')}.",
            )
        return user

    return _check
