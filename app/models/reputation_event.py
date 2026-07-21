from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.reputation_profile import ReputationState


class ReputationEvent(Base):
    """평판 계산 및 상태 전이의 변경 불가 감사 로그."""

    __tablename__ = "reputation_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    rating_id: Mapped[int | None] = mapped_column(
        ForeignKey("response_quality_ratings.id", ondelete="SET NULL"), nullable=True
    )
    from_state: Mapped[ReputationState | None] = mapped_column(
        Enum(ReputationState, name="reputation_state", create_type=False), nullable=True
    )
    to_state: Mapped[ReputationState] = mapped_column(
        Enum(ReputationState, name="reputation_state", create_type=False)
    )
    kind: Mapped[str] = mapped_column(String(64))
    score_snapshot: Mapped[float] = mapped_column(Numeric(4, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
