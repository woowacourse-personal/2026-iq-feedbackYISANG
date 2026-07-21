"""응답 품질 평판 시스템

Revision ID: d4f7a2c19e63
Revises: 8c41f2a7d9b0
Create Date: 2026-07-21 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "d4f7a2c19e63"
down_revision: Union[str, Sequence[str], None] = "8c41f2a7d9b0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


QUALITY_REASONS = (
    "specific",
    "actionable",
    "clear_understanding",
    "generic",
    "misunderstood",
    "too_short",
    "copied_or_spam",
    "abusive",
)
RATING_STATUSES = ("active", "disputed", "voided")
REPUTATION_STATES = (
    "provisional",
    "healthy",
    "watch",
    "restricted",
    "suspended",
)


def upgrade() -> None:
    bind = op.get_bind()
    quality_reason = postgresql.ENUM(*QUALITY_REASONS, name="quality_reason")
    rating_status = postgresql.ENUM(
        *RATING_STATUSES, name="quality_rating_status"
    )
    reputation_state = postgresql.ENUM(
        *REPUTATION_STATES, name="reputation_state"
    )
    quality_reason.create(bind, checkfirst=True)
    rating_status.create(bind, checkfirst=True)
    reputation_state.create(bind, checkfirst=True)

    op.add_column(
        "responses",
        sa.Column(
            "content_fingerprint",
            sa.String(length=64),
            server_default=sa.text("md5(gen_random_uuid()::text)"),
            nullable=True,
        ),
    )
    # 기존 응답은 서비스 배포 전 생성된 레거시 데이터다. 각 행에 고유한 값을
    # 부여해 배포를 막지 않되, 이후 생성되는 응답부터 실제 정규화 해시를 쓴다.
    op.execute(
        "UPDATE responses "
        "SET content_fingerprint = md5('legacy:' || id::text) "
        "WHERE content_fingerprint IS NULL"
    )
    op.alter_column("responses", "content_fingerprint", nullable=False)
    op.create_unique_constraint(
        "uq_responses_responder_fingerprint",
        "responses",
        ["responder_id", "content_fingerprint"],
    )

    op.create_table(
        "response_quality_ratings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("response_id", sa.Integer(), nullable=False),
        sa.Column("rater_id", sa.Integer(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column(
            "reason_code",
            postgresql.ENUM(
                *QUALITY_REASONS, name="quality_reason", create_type=False
            ),
            nullable=True,
        ),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "status",
            postgresql.ENUM(
                *RATING_STATUSES,
                name="quality_rating_status",
                create_type=False,
            ),
            server_default="active",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "score BETWEEN 1 AND 5",
            name="ck_response_quality_ratings_quality_score_range",
        ),
        sa.CheckConstraint(
            "score > 2 OR (reason_code IS NOT NULL AND "
            "comment IS NOT NULL AND length(trim(comment)) >= 20)",
            name="ck_response_quality_ratings_low_score_requires_reason_comment",
        ),
        sa.ForeignKeyConstraint(
            ["rater_id"],
            ["users.id"],
            name="fk_response_quality_ratings_rater_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["response_id"],
            ["responses.id"],
            name="fk_response_quality_ratings_response_id_responses",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_response_quality_ratings"),
        sa.UniqueConstraint(
            "response_id", name="uq_response_quality_ratings_response_id"
        ),
    )
    op.create_index(
        "ix_response_quality_ratings_rater_id",
        "response_quality_ratings",
        ["rater_id"],
    )
    op.create_index(
        "ix_response_quality_ratings_created_at",
        "response_quality_ratings",
        ["created_at"],
    )

    op.create_table(
        "reputation_profiles",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            postgresql.ENUM(
                *REPUTATION_STATES, name="reputation_state", create_type=False
            ),
            server_default="provisional",
            nullable=False,
        ),
        sa.Column(
            "quality_score",
            sa.Numeric(precision=4, scale=2),
            server_default="3.50",
            nullable=False,
        ),
        sa.Column("rating_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "distinct_rater_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "restricted_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column(
            "ratings_since_restriction",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "evaluated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_reputation_profiles_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name="pk_reputation_profiles"),
    )

    op.create_table(
        "reputation_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("rating_id", sa.Integer(), nullable=True),
        sa.Column(
            "from_state",
            postgresql.ENUM(
                *REPUTATION_STATES, name="reputation_state", create_type=False
            ),
            nullable=True,
        ),
        sa.Column(
            "to_state",
            postgresql.ENUM(
                *REPUTATION_STATES, name="reputation_state", create_type=False
            ),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column(
            "score_snapshot", sa.Numeric(precision=4, scale=2), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["rating_id"],
            ["response_quality_ratings.id"],
            name="fk_reputation_events_rating_id_response_quality_ratings",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_reputation_events_user_id_users",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_reputation_events"),
    )
    op.create_index(
        "ix_reputation_events_user_id", "reputation_events", ["user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_reputation_events_user_id", table_name="reputation_events")
    op.drop_table("reputation_events")
    op.drop_table("reputation_profiles")
    op.drop_index(
        "ix_response_quality_ratings_created_at",
        table_name="response_quality_ratings",
    )
    op.drop_index(
        "ix_response_quality_ratings_rater_id",
        table_name="response_quality_ratings",
    )
    op.drop_table("response_quality_ratings")
    op.drop_constraint(
        "uq_responses_responder_fingerprint", "responses", type_="unique"
    )
    op.drop_column("responses", "content_fingerprint")

    bind = op.get_bind()
    postgresql.ENUM(name="reputation_state").drop(bind, checkfirst=True)
    postgresql.ENUM(name="quality_rating_status").drop(bind, checkfirst=True)
    postgresql.ENUM(name="quality_reason").drop(bind, checkfirst=True)
