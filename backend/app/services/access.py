"""Document access control: per-user workspaces + shared-library ACL.

A document is either:
- Private (owner_id set): ONLY its owner may list, retrieve, cite, view
  chunks of, reindex or delete it. Admins deliberately cannot read private
  workspaces either — they see aggregate counts/storage in admin stats,
  never filenames, content, chunks or the owner's questions. Visibility
  settings do not widen this.
- Shared (owner_id NULL, the company library): admins manage it, and
  visibility applies to everyone else — "all" every signed-in user,
  "admin_only" admins only, "restricted" admins plus the user ids in
  allowed_user_ids_json.

Enforced in the retrieval layer (hybrid_search filters candidates by the
requesting user, for both vector and BM25 hits) and in the documents API,
not just hidden in the UI. The admin API applies the same rule to traces:
only the admin's own questions/answers are readable there.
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


def is_private(doc: Document) -> bool:
    return doc.owner_id is not None


def can_access(user: Optional[User], doc: Document) -> bool:
    """user=None means an internal/system caller (golden-set runner, seed).

    Note the order: the private check comes BEFORE the admin check, so an
    admin asking chat about another user's private document gets nothing
    from it — exactly like any other non-owner.
    """
    if user is None:
        return True
    if doc.owner_id is not None:
        return doc.owner_id == user.id
    if user.role == "admin":
        return True
    if doc.visibility == "all":
        return True
    if doc.visibility == "restricted":
        return user.id in allowed_user_ids(doc)
    return False  # admin_only and anything unknown fail closed


def can_manage(user: User, doc: Document) -> bool:
    """Delete/reindex/detail: the owner for private docs, admins for shared.

    An admin who wants a private document gone can disable the owner's
    account; they cannot read or delete the document itself.
    """
    if doc.owner_id is not None:
        return doc.owner_id == user.id
    return user.role == "admin"
