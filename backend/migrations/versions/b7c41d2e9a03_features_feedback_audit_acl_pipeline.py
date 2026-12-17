"""features: feedback, audit log, document ACL, trace pipeline

Revision ID: b7c41d2e9a03
Revises: 816ae3bb4365
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7c41d2e9a03"
down_revision: Union[str, None] = "816ae3bb4365"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("document", sa.Column("visibility", sa.String(), nullable=False,
                                        server_default="all"))
    op.add_column("document", sa.Column("allowed_user_ids_json", sa.Text(), nullable=True))
    op.add_column("trace", sa.Column("pipeline_json", sa.Text(), nullable=True))
    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("trace_id", sa.String(), nullable=False),
        sa.Column("rating", sa.String(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["trace_id"], ["trace.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "trace_id", name="uq_feedback_user_trace"),
    )
    op.create_index("ix_feedback_trace_id", "feedback", ["trace_id"])
    op.create_index("ix_feedback_user_id", "feedback", ["user_id"])
    op.create_table(
        "auditlog",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("target_type", sa.String(), nullable=False),
        sa.Column("target_id", sa.String(), nullable=False),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_auditlog_action", "auditlog", ["action"])
    op.create_index("ix_auditlog_created_at", "auditlog", ["created_at"])
    op.create_index("ix_auditlog_user_id", "auditlog", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_auditlog_user_id", table_name="auditlog")
    op.drop_index("ix_auditlog_created_at", table_name="auditlog")
    op.drop_index("ix_auditlog_action", table_name="auditlog")
    op.drop_table("auditlog")
    op.drop_index("ix_feedback_user_id", table_name="feedback")
    op.drop_index("ix_feedback_trace_id", table_name="feedback")
    op.drop_table("feedback")
    op.drop_column("trace", "pipeline_json")
    op.drop_column("document", "allowed_user_ids_json")
    op.drop_column("document", "visibility")
