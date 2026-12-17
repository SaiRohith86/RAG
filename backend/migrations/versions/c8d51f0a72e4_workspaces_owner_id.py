"""workspaces: document owner_id, per-owner duplicate scope

Revision ID: c8d51f0a72e4
Revises: b7c41d2e9a03

Existing documents keep owner_id NULL = shared/company library, so the
enterprise behavior is unchanged. content_hash stops being globally
unique (two users may upload the same file privately) and becomes
unique per owner instead.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c8d51f0a72e4"
down_revision: Union[str, None] = "b7c41d2e9a03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("document") as batch:
        batch.add_column(sa.Column("owner_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_document_owner_id_user", "user", ["owner_id"], ["id"])
        batch.create_unique_constraint(
            "uq_document_owner_content_hash", ["owner_id", "content_hash"])
    op.create_index("ix_document_owner_id", "document", ["owner_id"])
    # content_hash was a UNIQUE index; duplicates are now per-owner.
    op.drop_index("ix_document_content_hash", table_name="document")
    op.create_index("ix_document_content_hash", "document", ["content_hash"])


def downgrade() -> None:
    # NOTE: fails if two owners uploaded identical content (the old
    # globally-unique content_hash cannot represent that); delete the
    # duplicates first.
    op.drop_index("ix_document_content_hash", table_name="document")
    op.create_index("ix_document_content_hash", "document", ["content_hash"], unique=True)
    op.drop_index("ix_document_owner_id", table_name="document")
    with op.batch_alter_table("document") as batch:
        batch.drop_constraint("uq_document_owner_content_hash", type_="unique")
        batch.drop_constraint("fk_document_owner_id_user", type_="foreignkey")
        batch.drop_column("owner_id")
