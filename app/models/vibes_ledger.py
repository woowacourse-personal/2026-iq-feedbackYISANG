import enum
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class VibesReason(enum.Enum):
    signup_bonus = "signup_bonus"
    submission_cost = "submission_cost"
    response_reward = "response_reward"


class VibesLedger(Base):
    """Vibes 증감 원장. 모든 잔액 변경은 이 테이블의 insert로만 일어난다."""

    __tablename__ = "vibes_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    delta: Mapped[int]
    reason: Mapped[VibesReason] = mapped_column(Enum(VibesReason, name="vibes_reason"))
    # 관련 submission/response id (signup_bonus는 None)
    ref_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
