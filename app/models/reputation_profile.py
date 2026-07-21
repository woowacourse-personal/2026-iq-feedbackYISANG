import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Numeric, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ReputationState(enum.Enum):
    provisional = "provisional"
    healthy = "healthy"
    watch = "watch"
    restricted = "restricted"
    suspended = "suspended"


class ReputationProfile(Base):
    """평가 원본에서 계산한 사용자 평판 캐시.

    평판의 근거는 ResponseQualityRating이며, 이 행은 조회와 권한 검사를 위한
    캐시다. 재계산 시 언제든 원본 평가로 복원할 수 있다.
    """

    __tablename__ = "reputation_profiles"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[ReputationState] = mapped_column(
        Enum(ReputationState, name="reputation_state"),
        default=ReputationState.provisional,
        server_default="provisional",
    )
    quality_score: Mapped[float] = mapped_column(
        Numeric(4, 2), default=3.5, server_default="3.50"
    )
    rating_count: Mapped[int] = mapped_column(default=0, server_default="0")
    distinct_rater_count: Mapped[int] = mapped_column(default=0, server_default="0")
    restricted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ratings_since_restriction: Mapped[int] = mapped_column(
        default=0, server_default="0"
    )
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    version: Mapped[int] = mapped_column(default=1, server_default="1")
