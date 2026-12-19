"""google sign-in: user.google_sub

Revision ID: d4e8a1b6c902
Revises: c8d51f0a72e4

Nullable + unique: password-only accounts keep NULL; a Google account can
link to at most one user (linking is by Google-verified email).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4e8a1b6c902"
down_revision: Union[str, None] = "c8d51f0a72e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("user") as batch:
        batch.add_column(sa.Column("google_sub", sa.String(), nullable=True))
    op.create_index("ix_user_google_sub", "user", ["google_sub"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_user_google_sub", table_name="user")
    with op.batch_alter_table("user") as batch:
        batch.drop_column("google_sub")
