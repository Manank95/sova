from typing import Any

from sqlalchemy.orm import Session

from finclaude.models import AuditLog


def record(
    session: Session,
    actor_kind: str,
    action: str,
    actor_id: str | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    session_id: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_kind=actor_kind,
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        before=before,
        after=after,
        context=context or {},
        session_id=session_id,
    )
    session.add(entry)
    return entry
