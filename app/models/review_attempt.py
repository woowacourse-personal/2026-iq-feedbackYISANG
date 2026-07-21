from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def _default_attempt_expiry() -> datetime:
    return datetime.now(UTC) + timedelta(hours=2)


class ReviewAttempt(Base):
    """서비스를 실제로 열어본 뒤 응답했는지 확인하는 서버 측 시도 기록."""

    __tablename__ = "review_attempts"
    __table_args__ = (
        Index(
            "ix_review_attempts_open",
            "reviewer_id",
            "submission_id",
            "expires_at",
            postgresql_where=text("submitted_response_id IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    submission_id: Mapped[int] = mapped_column(
        ForeignKey("submissions.id", ondelete="CASCADE"), index=True
    )
    reviewer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    target_opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_default_attempt_expiry,
        server_default=text("(now() + interval '2 hours')"),
    )
    submitted_response_id: Mapped[int | None] = mapped_column(
        ForeignKey("responses.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )
