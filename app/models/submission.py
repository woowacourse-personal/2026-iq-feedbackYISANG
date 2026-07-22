import enum
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.response import Response
    from app.models.submission_preview import SubmissionPreview
    from app.models.user import User


class SubmissionStatus(enum.Enum):
    pending = "pending"
    collecting = "collecting"
    completed = "completed"
    expired = "expired"
    cancelled = "cancelled"


def _default_expires_at() -> datetime:
    return datetime.now(UTC) + timedelta(days=14)


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (
        CheckConstraint(
            "responses_needed = 3", name="responses_needed_fixed"
        ),
        Index(
            "ix_submissions_active_expires_at",
            "expires_at",
            postgresql_where=text("status IN ('pending', 'collecting')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    request_key: Mapped[UUID] = mapped_column(
        Uuid,
        default=uuid4,
        server_default=func.gen_random_uuid(),
        unique=True,
    )
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    url: Mapped[str] = mapped_column(String(2048))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[SubmissionStatus] = mapped_column(
        Enum(SubmissionStatus, name="submission_status"),
        default=SubmissionStatus.pending,
        server_default="pending",
    )
    responses_needed: Mapped[int] = mapped_column(default=3, server_default="3")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_default_expires_at,
        server_default=text("(now() + interval '14 days')"),
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    requester: Mapped["User"] = relationship(back_populates="submissions")
    responses: Mapped[list["Response"]] = relationship(back_populates="submission")
    preview: Mapped["SubmissionPreview | None"] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )
