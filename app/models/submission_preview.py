from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.database import Base


class SubmissionPreview(Base):
    """요청 URL에서 한 번 캡처해 자체 보관하는 사이트 미리보기."""

    __tablename__ = "submission_previews"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'ready', 'failed')",
            name="submission_preview_status",
        ),
        CheckConstraint(
            "version >= 0",
            name="submission_preview_version_non_negative",
        ),
        CheckConstraint(
            "attempt_count BETWEEN 0 AND 3",
            name="submission_preview_attempt_count_range",
        ),
        CheckConstraint(
            "image_data IS NULL OR octet_length(image_data) <= 524288",
            name="submission_preview_size_limit",
        ),
        CheckConstraint(
            "(status = 'ready' AND image_data IS NOT NULL "
            "AND content_type = 'image/webp' AND version > 0) "
            "OR (status <> 'ready' AND image_data IS NULL "
            "AND content_type IS NULL)",
            name="submission_preview_ready_consistency",
        ),
        Index(
            "ix_submission_previews_due",
            "status",
            "next_attempt_at",
            postgresql_where=text("status IN ('pending', 'processing')"),
        ),
    )

    submission_id: Mapped[int] = mapped_column(
        ForeignKey("submissions.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending"
    )
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    attempt_count: Mapped[int] = mapped_column(
        SmallInteger, default=0, server_default="0"
    )
    content_type: Mapped[str | None] = mapped_column(String(32))
    image_data: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    source_kind: Mapped[str | None] = mapped_column(String(32))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    submission = relationship("Submission", back_populates="preview")
