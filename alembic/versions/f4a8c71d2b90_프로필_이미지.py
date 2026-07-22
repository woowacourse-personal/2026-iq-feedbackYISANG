"""프로필 이미지

Revision ID: f4a8c71d2b90
Revises: e7b2a9146c30
Create Date: 2026-07-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f4a8c71d2b90"
down_revision: Union[str, Sequence[str], None] = "e7b2a9146c30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("github_avatar_url", sa.String(length=2048), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column(
            "avatar_version",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_users_avatar_version_non_negative"),
        "users",
        "avatar_version >= 0",
    )
    op.create_table(
        "profile_images",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("content_type", sa.String(length=32), nullable=False),
        sa.Column("image_data", sa.LargeBinary(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "content_type = 'image/webp'",
            name=op.f("ck_profile_images_profile_image_webp_only"),
        ),
        sa.CheckConstraint(
            "octet_length(image_data) <= 131072",
            name=op.f("ck_profile_images_profile_image_size_limit"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_profile_images_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_profile_images")),
    )


def downgrade() -> None:
    op.drop_table("profile_images")
    op.drop_constraint(
        op.f("ck_users_avatar_version_non_negative"),
        "users",
        type_="check",
    )
    op.drop_column("users", "avatar_version")
    op.drop_column("users", "github_avatar_url")
