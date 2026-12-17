"""Document-level access control.

Visibility values on Document:
- "all": every signed-in user may retrieve/list it (default, unchanged).
- "admin_only": only admins.
- "restricted": admins plus the user ids in allowed_user_ids_json.

Enforced in the retrieval layer (hybrid_search filters candidates by the
requesting user) and in the documents API, not just hidden in the UI.
"""
import json
from typing import List, Optional

from backend.app.models import Document, User

VISIBILITIES = ("all", "admin_only", "restricted")


def allowed_user_ids(doc: Document) -> List[int]:
    if not doc.allowed_user_ids_json:
        return []
    try:
        return [int(x) for x in json.loads(doc.allowed_user_ids_json)]
    except (ValueError, TypeError):
        return []


def can_access(user: Optional[User], doc: Document) -> bool:
    """user=None means an internal/system caller (golden-set runner, seed)."""
    if user is None or user.role == "admin":
        return True
    if doc.visibility == "all":
        return True
    if doc.visibility == "restricted":
        return user.id in allowed_user_ids(doc)
    return False  # admin_only and anything unknown fail closed
