import enum
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Index, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class VibesReason(enum.Enum):
    signup_bonus = "signup_bonus"
    submission_cost = "submission_cost"
    response_reward = "response_reward"
    submission_refund = "submission_refund"


class VibesLedger(Base):
    """Vibes 증감 원장. 모든 잔액 변경은 이 테이블의 insert로만 일어난다."""

    __tablename__ = "vibes_ledger"
    __table_args__ = (
        CheckConstraint(
            "("
            "reason = 'signup_bonus' AND delta = 3 AND ref_id IS NULL"
            ") OR ("
            "reason = 'submission_cost' AND delta = -3 AND ref_id IS NOT NULL"
            ") OR ("
            "reason = 'response_reward' AND delta = 1 AND ref_id IS NOT NULL"
            ") OR ("
            "reason = 'submission_refund' AND delta BETWEEN 1 AND 3 "
            "AND ref_id IS NOT NULL"
            ")",
            name="reason_delta_ref_consistent",
        ),
        Index(
            "uq_vibes_ledger_signup_bonus_user",
            "user_id",
            unique=True,
            postgresql_where=text("reason = 'signup_bonus'"),
        ),
        Index(
            "uq_vibes_ledger_submission_cost_ref",
            "ref_id",
            unique=True,
            postgresql_where=text("reason = 'submission_cost'"),
        ),
        Index(
            "uq_vibes_ledger_response_reward_ref",
            "ref_id",
            unique=True,
            postgresql_where=text("reason = 'response_reward'"),
        ),
        Index(
            "uq_vibes_ledger_submission_refund_ref",
            "ref_id",
            unique=True,
            postgresql_where=text("reason = 'submission_refund'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    delta: Mapped[int]
    reason: Mapped[VibesReason] = mapped_column(Enum(VibesReason, name="vibes_reason"))
    # 관련 submission/response id (signup_bonus는 None)
    ref_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
