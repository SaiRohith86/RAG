"""Audit log: record who did what. Never breaks the request it audits."""
import logging
from typing import Optional

from sqlmodel import Session

from backend.app.database import get_engine
from backend.app.models import AuditLog, User

log = logging.getLogger(__name__)


def record_audit(session: Session, user: Optional[User], action: str,
                 target_type: str = "", target_id: object = "", details: str = "") -> None:
    # Own session: committing the caller's session would expire its objects
    # (model_dump() then returns {}), breaking response building.
    try:
        with Session(get_engine()) as own:
            own.add(AuditLog(
            user_id=user.id if user else None,
            user_email=user.email if user else "",
            action=action,
            target_type=target_type,
            target_id=str(target_id),
                details=details[:500],
            ))
            own.commit()
    except Exception:  # audit must never fail the audited action
        log.exception("Failed to write audit log for %s", action)
