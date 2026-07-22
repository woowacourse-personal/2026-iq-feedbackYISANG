from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, LargeBinary, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ProfileImage(Base):
    """사용자가 직접 올린 프로필 이미지.

    큰 바이너리를 users 행과 분리해 게시판의 사용자 조회가 무거워지지 않게 한다.
    """

    __tablename__ = "profile_images"
    __table_args__ = (
        CheckConstraint(
            "content_type = 'image/webp'",
            name="profile_image_webp_only",
        ),
        CheckConstraint(
            "octet_length(image_data) <= 131072",
            name="profile_image_size_limit",
        ),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    content_type: Mapped[str] = mapped_column(String(32))
    image_data: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
