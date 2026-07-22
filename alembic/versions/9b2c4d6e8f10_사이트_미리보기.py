"""사이트 미리보기

Revision ID: 9b2c4d6e8f10
Revises: f4a8c71d2b90
Create Date: 2026-07-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "9b2c4d6e8f10"
down_revision: Union[str, Sequence[str], None] = "f4a8c71d2b90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "submission_previews",
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "attempt_count",
            sa.SmallInteger(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("content_type", sa.String(length=32), nullable=True),
        sa.Column("image_data", sa.LargeBinary(), nullable=True),
        sa.Column("source_kind", sa.String(length=32), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'ready', 'failed')",
            name=op.f("ck_submission_previews_submission_preview_status"),
        ),
        sa.CheckConstraint(
            "version >= 0",
            name=op.f(
                "ck_submission_previews_submission_preview_version_non_negative"
            ),
        ),
        sa.CheckConstraint(
            "attempt_count BETWEEN 0 AND 3",
            name=op.f(
                "ck_submission_previews_submission_preview_attempt_count_range"
            ),
        ),
        sa.CheckConstraint(
            "image_data IS NULL OR octet_length(image_data) <= 524288",
            name=op.f("ck_submission_previews_submission_preview_size_limit"),
        ),
        sa.CheckConstraint(
            "(status = 'ready' AND image_data IS NOT NULL "
            "AND content_type = 'image/webp' AND version > 0) "
            "OR (status <> 'ready' AND image_data IS NULL "
            "AND content_type IS NULL)",
            name=op.f(
                "ck_submission_previews_submission_preview_ready_consistency"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["submissions.id"],
            name=op.f("fk_submission_previews_submission_id_submissions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "submission_id", name=op.f("pk_submission_previews")
        ),
    )
    op.create_index(
        "ix_submission_previews_due",
        "submission_previews",
        ["status", "next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'processing')"),
    )
    # 네트워크 호출은 migration에서 하지 않는다. 기존 요청은 pending 행만
    # 만든 뒤 배포 후 제한된 backfill 작업이 순서대로 캡처한다.
    op.execute(
        sa.text(
            "INSERT INTO submission_previews (submission_id) "
            "SELECT id FROM submissions ON CONFLICT DO NOTHING"
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_submission_previews_due",
        table_name="submission_previews",
        postgresql_where=sa.text("status IN ('pending', 'processing')"),
    )
    op.drop_table("submission_previews")
