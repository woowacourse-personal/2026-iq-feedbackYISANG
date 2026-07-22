from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.response import Response
    from app.models.submission import Submission


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        # 잔액 음수 방지를 DB 레벨에서도 보장 (절대 원칙 2)
        CheckConstraint("vibes_balance >= 0", name="vibes_balance_non_negative"),
        CheckConstraint("avatar_version >= 0", name="avatar_version_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    github_username: Mapped[str] = mapped_column(String(255))
    github_avatar_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255))
    # 원장(VibesLedger) 합계의 캐시. services/vibes.py를 통해서만 갱신한다.
    vibes_balance: Mapped[int] = mapped_column(default=0, server_default="0")
    # 프로필 이미지 URL의 캐시 버스터. 이미지가 바뀔 때만 증가한다.
    avatar_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    submissions: Mapped[list["Submission"]] = relationship(back_populates="requester")
    responses: Mapped[list["Response"]] = relationship(back_populates="responder")
