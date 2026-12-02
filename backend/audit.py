import hashlib
import json
from typing import Any, Optional
from sqlalchemy.orm import Session
from models import AuditLog


def compute_sha256(payload: Any) -> str:
    if isinstance(payload, bytes):
        raw = payload
    elif isinstance(payload, str):
        raw = payload.encode("utf-8")
    else:
        raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def record_audit_event(
    db: Session,
    *,
    actor_id: str,
    action_type: str,
    target_entity: str,
    target_id: int,
    old_value: Optional[dict[str, Any]] = None,
    new_value: Optional[dict[str, Any]] = None,
    raw_source: Any = None,
) -> AuditLog:
    hash_input = raw_source if raw_source is not None else {
        "actor_id": actor_id,
        "action_type": action_type,
        "target_entity": target_entity,
        "target_id": target_id,
        "old_value": old_value,
        "new_value": new_value,
    }
    entry = AuditLog(
        actor_id=actor_id,
        action_type=action_type,
        target_entity=target_entity,
        target_id=target_id,
        old_value=old_value,
        new_value=new_value,
        source_hash=compute_sha256(hash_input),
    )
    db.add(entry)
    return entry