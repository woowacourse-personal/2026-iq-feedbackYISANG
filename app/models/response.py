from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.submission import Submission
    from app.models.user import User


class Response(Base):
    __tablename__ = "responses"
    __table_args__ = (
        # 동일 유저의 동일 submission 중복 응답 차단 (절대 원칙 4)
        UniqueConstraint(
            "submission_id", "responder_id", name="uq_responses_submission_responder"
        ),
        CheckConstraint(
            "answer_2_interest_score BETWEEN 1 AND 5", name="interest_score_range"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(
        ForeignKey("submissions.id"), index=True
    )
    responder_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # 최소 15자 검증은 애플리케이션 레이어(폼 검증)에서 수행한다.
    answer_1_understanding: Mapped[str] = mapped_column(Text)
    answer_2_interest_score: Mapped[int]
    answer_2_reason: Mapped[str] = mapped_column(Text)
    answer_3_price_sensitivity: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    submission: Mapped["Submission"] = relationship(back_populates="responses")
    responder: Mapped["User"] = relationship(back_populates="responses")
