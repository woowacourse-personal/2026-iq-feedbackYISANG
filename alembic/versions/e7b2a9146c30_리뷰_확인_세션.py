"""리뷰 확인 세션

Revision ID: e7b2a9146c30
Revises: d4f7a2c19e63
Create Date: 2026-07-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "e7b2a9146c30"
down_revision: Union[str, Sequence[str], None] = "d4f7a2c19e63"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "review_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("target_opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(now() + interval '2 hours')"),
            nullable=False,
        ),
        sa.Column("submitted_response_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["reviewer_id"],
            ["users.id"],
            name="fk_review_attempts_reviewer_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["submissions.id"],
            name="fk_review_attempts_submission_id_submissions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_response_id"],
            ["responses.id"],
            name="fk_review_attempts_submitted_response_id_responses",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_review_attempts"),
        sa.UniqueConstraint(
            "submitted_response_id",
            name="uq_review_attempts_submitted_response_id",
        ),
    )
    op.create_index(
        "ix_review_attempts_submission_id",
        "review_attempts",
        ["submission_id"],
    )
    op.create_index(
        "ix_review_attempts_reviewer_id",
        "review_attempts",
        ["reviewer_id"],
    )
    op.create_index(
        "ix_review_attempts_open",
        "review_attempts",
        ["reviewer_id", "submission_id", "expires_at"],
        postgresql_where=sa.text("submitted_response_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_review_attempts_open", table_name="review_attempts")
    op.drop_index("ix_review_attempts_reviewer_id", table_name="review_attempts")
    op.drop_index("ix_review_attempts_submission_id", table_name="review_attempts")
    op.drop_table("review_attempts")
