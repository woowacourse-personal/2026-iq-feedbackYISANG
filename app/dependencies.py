from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ReputationProfile, ReputationState, User


_ACCOUNT_REPUTATION_LABELS = {
    ReputationState.provisional: "평가 수집 중",
    ReputationState.healthy: "좋은 신호",
    ReputationState.watch: "개선 관찰 중",
    ReputationState.restricted: "개선 필요",
    ReputationState.suspended: "이용 정지",
}


def account_reputation_context(
    profile: ReputationProfile | None = None,
    *,
    state: ReputationState | str | None = None,
    quality_score: float | None = None,
) -> dict[str, str | None]:
    """계정 메뉴용 품질 신호를 DB 변경 없이 작게 직렬화한다."""
    resolved_state = profile.state if profile is not None else state
    if isinstance(resolved_state, str):
        resolved_state = ReputationState(resolved_state)
    if resolved_state is None:
        resolved_state = ReputationState.provisional

    resolved_score = profile.quality_score if profile is not None else quality_score
    score = None
    if resolved_state != ReputationState.provisional and resolved_score is not None:
        score = f"{float(resolved_score):.1f}"
    return {
        "state": resolved_state.value,
        "label": _ACCOUNT_REPUTATION_LABELS[resolved_state],
        "score": score,
    }


def get_current_user(
    request: Request, db: Session = Depends(get_db)
) -> User | None:
    """세션 쿠키의 user_id로 현재 로그인 유저를 조회한다. 비로그인 시 None."""
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    row = db.execute(
        select(User, ReputationProfile)
        .outerjoin(ReputationProfile, ReputationProfile.user_id == User.id)
        .where(User.id == user_id)
    ).one_or_none()
    if row is None:
        # 세션은 있는데 유저가 없으면(삭제 등) 세션을 정리한다.
        request.session.clear()
        return None
    user, profile = row
    request.state.account_reputation = account_reputation_context(profile)
    return user


def require_user(user: User | None = Depends(get_current_user)) -> User:
    """로그인이 필요한 페이지용. 비로그인 시 GitHub 로그인으로 보낸다."""
    if user is None:
        raise HTTPException(
            status_code=303, headers={"Location": "/auth/github/login"}
        )
    return user
