"""Document access control: per-user workspaces + shared-library ACL.

A document is either:
- Private (owner_id set): only its owner (and admins) may list, retrieve
  or cite it. Visibility settings do not widen this.
- Shared (owner_id NULL, the company library): visibility applies -
  "all" every signed-in user, "admin_only" admins only, "restricted"
  admins plus the user ids in allowed_user_ids_json.

Enforced in the retrieval layer (hybrid_search filters candidates by the
requesting user, for both vector and BM25 hits) and in the documents API,
not just hidden in the UI.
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
    if doc.owner_id is not None:
        return doc.owner_id == user.id
    if doc.visibility == "all":
        return True
    if doc.visibility == "restricted":
        return user.id in allowed_user_ids(doc)
    return False  # admin_only and anything unknown fail closed


def can_manage(user: User, doc: Document) -> bool:
    """Delete/reindex/detail: admins manage everything, users only their own."""
    return user.role == "admin" or (doc.owner_id is not None and doc.owner_id == user.id)
