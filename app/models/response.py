from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.response_quality_rating import ResponseQualityRating
    from app.models.submission import Submission
    from app.models.user import User


class Response(Base):
    __tablename__ = "responses"
    __table_args__ = (
        # 동일 유저의 동일 submission 중복 응답 차단 (절대 원칙 4)
        UniqueConstraint(
            "submission_id", "responder_id", name="uq_responses_submission_responder"
        ),
        UniqueConstraint(
            "responder_id",
            "content_fingerprint",
            name="uq_responses_responder_fingerprint",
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
    # 최소 길이 검증은 애플리케이션 레이어(폼 검증)에서 수행한다.
    answer_1_understanding: Mapped[str] = mapped_column(Text)
    answer_2_interest_score: Mapped[int]
    answer_2_reason: Mapped[str] = mapped_column(Text)
    answer_3_price_sensitivity: Mapped[str | None] = mapped_column(Text)
    # 정규화된 1·2번 답변의 SHA-256. 같은 사용자의 복사 답변을 차단한다.
    content_fingerprint: Mapped[str] = mapped_column(
        String(64),
        # Pre-deploy migration 뒤에도 이전 앱 이미지가 잠시 응답을 저장할 수
        # 있어야 한다. 신규 앱은 항상 SHA-256을 명시하고, 이전 앱에만 충돌
        # 가능성이 사실상 없는 임시 fingerprint를 DB가 채운다.
        server_default=text("md5(gen_random_uuid()::text)"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    submission: Mapped["Submission"] = relationship(back_populates="responses")
    responder: Mapped["User"] = relationship(back_populates="responses")
    quality_rating: Mapped["ResponseQualityRating | None"] = relationship(
        back_populates="response", uselist=False
    )
