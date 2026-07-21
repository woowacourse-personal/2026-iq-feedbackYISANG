"""요청 만료와 원장 멱등성

Revision ID: 8c41f2a7d9b0
Revises: 3daf00c675e8
Create Date: 2026-07-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "8c41f2a7d9b0"
down_revision: Union[str, Sequence[str], None] = "3daf00c675e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # PostgreSQL enum 신규 값은 추가한 트랜잭션이 commit되기 전에는 CHECK나
    # 인덱스 조건에서 사용할 수 없다. Alembic의 autocommit block으로 먼저
    # 확정한 뒤 나머지 스키마를 변경한다.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE submission_status ADD VALUE IF NOT EXISTS 'expired'")
        op.execute("ALTER TYPE submission_status ADD VALUE IF NOT EXISTS 'cancelled'")
        op.execute("ALTER TYPE vibes_reason ADD VALUE IF NOT EXISTS 'submission_refund'")

    op.add_column(
        "submissions",
        sa.Column(
            "request_key",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=True,
        ),
    )
    op.add_column(
        "submissions",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "submissions",
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE submissions "
        "SET request_key = gen_random_uuid(), "
        "expires_at = created_at + interval '14 days'"
    )
    op.alter_column("submissions", "request_key", nullable=False)
    op.alter_column(
        "submissions",
        "expires_at",
        nullable=False,
        server_default=sa.text("(now() + interval '14 days')"),
    )
    op.create_unique_constraint(
        op.f("uq_submissions_request_key"), "submissions", ["request_key"]
    )
    op.create_index(
        "ix_submissions_active_expires_at",
        "submissions",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'collecting')"),
    )
    op.create_check_constraint(
        "responses_needed_fixed",
        "submissions",
        "responses_needed = 3",
    )

    op.create_check_constraint(
        "reason_delta_ref_consistent",
        "vibes_ledger",
        "("
        "reason = 'signup_bonus' AND delta = 3 AND ref_id IS NULL"
        ") OR ("
        "reason = 'submission_cost' AND delta = -3 AND ref_id IS NOT NULL"
        ") OR ("
        "reason = 'response_reward' AND delta = 1 AND ref_id IS NOT NULL"
        ") OR ("
        "reason = 'submission_refund' AND delta BETWEEN 1 AND 3 "
        "AND ref_id IS NOT NULL"
        ")",
    )
    op.create_index(
        "uq_vibes_ledger_signup_bonus_user",
        "vibes_ledger",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("reason = 'signup_bonus'"),
    )
    op.create_index(
        "uq_vibes_ledger_submission_cost_ref",
        "vibes_ledger",
        ["ref_id"],
        unique=True,
        postgresql_where=sa.text("reason = 'submission_cost'"),
    )
    op.create_index(
        "uq_vibes_ledger_response_reward_ref",
        "vibes_ledger",
        ["ref_id"],
        unique=True,
        postgresql_where=sa.text("reason = 'response_reward'"),
    )
    op.create_index(
        "uq_vibes_ledger_submission_refund_ref",
        "vibes_ledger",
        ["ref_id"],
        unique=True,
        postgresql_where=sa.text("reason = 'submission_refund'"),
    )


def downgrade() -> None:
    op.drop_index("uq_vibes_ledger_submission_refund_ref", table_name="vibes_ledger")
    op.drop_index("uq_vibes_ledger_response_reward_ref", table_name="vibes_ledger")
    op.drop_index("uq_vibes_ledger_submission_cost_ref", table_name="vibes_ledger")
    op.drop_index("uq_vibes_ledger_signup_bonus_user", table_name="vibes_ledger")
    op.drop_constraint(
        op.f("ck_vibes_ledger_reason_delta_ref_consistent"),
        "vibes_ledger",
        type_="check",
    )

    op.drop_constraint(
        op.f("ck_submissions_responses_needed_fixed"),
        "submissions",
        type_="check",
    )
    op.drop_index("ix_submissions_active_expires_at", table_name="submissions")
    op.drop_constraint(
        op.f("uq_submissions_request_key"), "submissions", type_="unique"
    )
    op.drop_column("submissions", "closed_at")
    op.drop_column("submissions", "expires_at")
    op.drop_column("submissions", "request_key")

    # PostgreSQL enum 값 삭제는 타입 재생성과 기존 데이터 변환이 필요하다.
    # 값이 남아 있어도 이전 앱/스키마와 호환되며, 초기 revision의 downgrade가
    # 최종적으로 enum 타입 자체를 제거한다.
