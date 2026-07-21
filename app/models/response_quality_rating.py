import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.response import Response


class QualityRatingStatus(enum.Enum):
    active = "active"
    disputed = "disputed"
    voided = "voided"


class QualityReason(enum.Enum):
    specific = "specific"
    actionable = "actionable"
    clear_understanding = "clear_understanding"
    generic = "generic"
    misunderstood = "misunderstood"
    too_short = "too_short"
    copied_or_spam = "copied_or_spam"
    abusive = "abusive"


class ResponseQualityRating(Base):
    """요청자가 응답의 유용성을 평가한 기록.

    서비스에 대한 호불호 점수와 섞이지 않도록 별도 테이블에 보관한다.
    한 응답은 요청자에게 한 번만 평가받을 수 있다.
    """

    __tablename__ = "response_quality_ratings"
    __table_args__ = (
        CheckConstraint("score BETWEEN 1 AND 5", name="quality_score_range"),
        CheckConstraint(
            "score > 2 OR (reason_code IS NOT NULL AND "
            "comment IS NOT NULL AND length(trim(comment)) >= 20)",
            name="low_score_requires_reason_comment",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    response_id: Mapped[int] = mapped_column(
        ForeignKey("responses.id", ondelete="CASCADE"), unique=True
    )
    rater_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    score: Mapped[int]
    reason_code: Mapped[QualityReason | None] = mapped_column(
        Enum(QualityReason, name="quality_reason"), nullable=True
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[QualityRatingStatus] = mapped_column(
        Enum(QualityRatingStatus, name="quality_rating_status"),
        default=QualityRatingStatus.active,
        server_default="active",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    response: Mapped["Response"] = relationship(back_populates="quality_rating")
