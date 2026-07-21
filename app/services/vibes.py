"""Wings 재화 처리 서비스 (내부 Vibes 식별자는 호환성을 위해 유지).

모든 Wings 증감은 이 모듈을 통해서만 일어난다 (절대 원칙 2).
- users.vibes_balance를 직접 UPDATE하지 않는다.
- VibesLedger insert 후 원장 합계로 잔액을 재계산해 캐시를 갱신한다.
- 잔액이 음수가 되는 트랜잭션은 거부한다.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import User, VibesLedger, VibesReason

SIGNUP_BONUS = 3
SUBMISSION_COST = -3
RESPONSE_REWARD = 1


class InsufficientVibesError(Exception):
    """잔액이 부족해 Wings를 차감할 수 없을 때 발생한다."""


def apply_delta(
    db: Session,
    *,
    user_id: int,
    delta: int,
    reason: VibesReason,
    ref_id: int | None = None,
) -> VibesLedger:
    """원장에 증감 내역을 기록하고 잔액 캐시를 원장 합계로 갱신한다.

    호출자의 트랜잭션 안에서 실행되며 commit은 호출자 책임이다.
    잔액이 음수가 되면 InsufficientVibesError를 던지므로,
    호출자는 예외 시 반드시 rollback해야 한다.
    """
    # 동시 차감 경쟁을 막기 위해 user 행을 잠근다.
    # FOR UPDATE 대신 FOR NO KEY UPDATE(key_share=True)를 쓰는 이유:
    # 같은 트랜잭션에서 users를 FK로 참조하는 행(submission/response)을 먼저
    # INSERT하면 user 행에 FOR KEY SHARE 락이 걸리는데, 동시 트랜잭션 둘 다
    # 그 상태에서 FOR UPDATE로 승격하려 하면 서로를 기다리는 데드락이 된다.
    # NO KEY UPDATE는 KEY SHARE와 충돌하지 않으면서 apply_delta끼리는 직렬화한다.
    # populate_existing은 identity map의 낡은 잔액 대신 잠근 시점의 값을 읽게 한다.
    user = db.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).scalar_one()

    entry = VibesLedger(user_id=user.id, delta=delta, reason=reason, ref_id=ref_id)
    db.add(entry)
    db.flush()

    balance = db.scalar(
        select(func.coalesce(func.sum(VibesLedger.delta), 0)).where(
            VibesLedger.user_id == user.id
        )
    )
    if balance < 0:
        raise InsufficientVibesError(
            f"날개가 부족합니다. (보유 {user.vibes_balance}개, 필요 {-delta}개)"
        )
    user.vibes_balance = balance
    return entry


def grant_signup_bonus(db: Session, user: User) -> VibesLedger | None:
    """가입 보너스 +3. 이미 지급된 유저에게는 다시 지급하지 않는다(멱등)."""
    # 조회-삽입 사이의 경쟁을 막는다. partial unique index도 마지막 방어선으로
    # 두지만, 행 잠금 뒤 확인하면 정상적인 동시 호출이 IntegrityError로 끝나지
    # 않고 두 번째 호출이 None을 돌려줄 수 있다.
    db.execute(
        select(User)
        .where(User.id == user.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).scalar_one()
    already = db.scalar(
        select(VibesLedger.id).where(
            VibesLedger.user_id == user.id,
            VibesLedger.reason == VibesReason.signup_bonus,
        )
    )
    if already is not None:
        return None
    return apply_delta(
        db, user_id=user.id, delta=SIGNUP_BONUS, reason=VibesReason.signup_bonus
    )
