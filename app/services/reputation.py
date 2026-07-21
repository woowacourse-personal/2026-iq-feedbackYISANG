"""응답 품질 평가, 평판 계산, 제한 정책.

평판은 공개 인기 점수가 아니라 응답의 구체성과 실행 가능성을 보호하기 위한
내부 품질 신호다. 원본 평가는 보존하고 ReputationProfile은 언제든 재계산 가능한
캐시로만 사용한다.
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import (
    QualityRatingStatus,
    QualityReason,
    ReputationEvent,
    ReputationProfile,
    ReputationState,
    Response,
    ResponseQualityRating,
    Submission,
    User,
)

PRIOR_MEAN = 3.5
PRIOR_WEIGHT = 3
RATING_WINDOW_DAYS = 180
MAX_RECENT_RATINGS = 20
MAX_RATINGS_PER_RATER = 3
MIN_RATINGS_FOR_STATE = 5
MIN_DISTINCT_RATERS_FOR_STATE = 3

LOW_SCORE_REASONS = {
    QualityReason.generic,
    QualityReason.misunderstood,
    QualityReason.too_short,
    QualityReason.copied_or_spam,
    QualityReason.abusive,
}

QUALITY_REASON_LABELS = {
    QualityReason.specific: "구체적인 근거가 있어요",
    QualityReason.actionable: "바로 개선에 활용할 수 있어요",
    QualityReason.clear_understanding: "서비스를 정확히 이해했어요",
    QualityReason.generic: "어디에나 붙일 수 있는 일반적인 답변이에요",
    QualityReason.misunderstood: "서비스 핵심을 충분히 이해하지 못했어요",
    QualityReason.too_short: "내용이 짧고 근거가 부족해요",
    QualityReason.copied_or_spam: "복사하거나 보상만 노린 답변으로 보여요",
    QualityReason.abusive: "공격적이거나 부적절한 표현이 있어요",
}

REPUTATION_STATE_LABELS = {
    ReputationState.provisional: "평가 수집 중",
    ReputationState.healthy: "좋은 신호",
    ReputationState.watch: "개선 관찰 중",
    ReputationState.restricted: "요청 등록 제한",
    ReputationState.suspended: "이용 정지",
}


class RatingError(Exception):
    """품질 평가 규칙 위반. 메시지를 사용자에게 보여줄 수 있다."""


class RatingNotFoundError(RatingError):
    pass


class RatingPermissionError(RatingError):
    pass


class DuplicateRatingError(RatingError):
    pass


def _non_space_length(value: str | None) -> int:
    return len(re.sub(r"\s+", "", value or ""))


def _parse_reason(value: str | None) -> QualityReason | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return QualityReason(value)
    except ValueError as exc:
        raise RatingError("올바른 평가 사유를 선택해주세요.") from exc


def rate_response(
    db: Session,
    *,
    submission_id: int,
    response_id: int,
    rater: User,
    score: int,
    reason_code: str | None,
    comment: str | None,
) -> ResponseQualityRating:
    """요청자가 응답 품질을 한 번 평가하고 평판 캐시를 갱신한다."""
    if not 1 <= score <= 5:
        raise RatingError("응답 품질 점수를 1~5 중에서 선택해주세요.")

    reason = _parse_reason(reason_code)
    comment = (comment or "").strip() or None
    if score <= 2:
        if reason not in LOW_SCORE_REASONS:
            raise RatingError("낮은 점수의 구체적인 사유를 선택해주세요.")
        if _non_space_length(comment) < 20:
            raise RatingError("1~2점 평가는 공백 제외 20자 이상의 설명이 필요합니다.")

    # 같은 응답에 대한 동시 중복 평가를 직렬화한다.
    response = db.execute(
        select(Response).where(Response.id == response_id).with_for_update()
    ).scalar_one_or_none()
    if response is None or response.submission_id != submission_id:
        raise RatingNotFoundError("평가할 응답을 찾을 수 없습니다.")

    submission = db.get(Submission, submission_id)
    if submission is None:
        raise RatingNotFoundError("요청을 찾을 수 없습니다.")
    if submission.requester_id != rater.id:
        raise RatingPermissionError(
            "요청자 본인만 도착한 응답을 평가할 수 있습니다."
        )
    if response.responder_id == rater.id:
        raise RatingPermissionError("자신이 작성한 응답은 평가할 수 없습니다.")

    existing = db.scalar(
        select(ResponseQualityRating.id).where(
            ResponseQualityRating.response_id == response.id
        )
    )
    if existing is not None:
        raise DuplicateRatingError("이미 평가한 응답입니다.")

    rating = ResponseQualityRating(
        response_id=response.id,
        rater_id=rater.id,
        score=score,
        reason_code=reason,
        comment=comment,
    )
    db.add(rating)
    db.flush()

    recalculate_profile(
        db, user_id=response.responder_id, trigger_rating_id=rating.id
    )
    db.commit()
    return rating


def _next_state(
    *,
    current: ReputationState,
    score: float,
    rating_count: int,
    distinct_rater_count: int,
    recovery_rating_count: int,
    recovery_distinct_raters: int,
) -> ReputationState:
    if current == ReputationState.suspended:
        return current

    if (
        rating_count < MIN_RATINGS_FOR_STATE
        or distinct_rater_count < MIN_DISTINCT_RATERS_FOR_STATE
    ):
        return ReputationState.provisional

    if current == ReputationState.restricted:
        if (
            recovery_rating_count >= 3
            and recovery_distinct_raters >= 2
            and score >= 3.1
        ):
            return ReputationState.watch
        return current

    if current == ReputationState.healthy:
        if score < 2.8:
            return ReputationState.restricted
        if score < 3.1:
            return ReputationState.watch
        return ReputationState.healthy

    if current == ReputationState.watch:
        if score < 2.8:
            return ReputationState.restricted
        if score >= 3.4:
            return ReputationState.healthy
        return ReputationState.watch

    if score < 2.8:
        return ReputationState.restricted
    if score < 3.3:
        return ReputationState.watch
    return ReputationState.healthy


def recalculate_profile(
    db: Session, *, user_id: int, trigger_rating_id: int | None = None
) -> ReputationProfile:
    """최근 평가로 보정 점수와 상태를 재계산한다.

    같은 요청자가 특정 리뷰어를 반복 평가해 과도한 영향력을 갖지 않도록 최근
    3개 평가만 하나의 평균 투표로 합친 뒤 Bayesian prior를 적용한다.
    """
    # 사용자 행 잠금으로 서로 다른 응답에 동시에 들어온 평가도 직렬화한다.
    user = db.execute(
        select(User).where(User.id == user_id).with_for_update()
    ).scalar_one_or_none()
    if user is None:
        raise RatingError("평가 대상 사용자를 찾을 수 없습니다.")

    profile = db.execute(
        select(ReputationProfile)
        .where(ReputationProfile.user_id == user_id)
        .with_for_update()
    ).scalar_one_or_none()
    if profile is None:
        profile = ReputationProfile(user_id=user_id)
        db.add(profile)
        db.flush()

    old_state = profile.state
    old_score = round(float(profile.quality_score), 2)
    old_rating_count = profile.rating_count
    old_distinct_rater_count = profile.distinct_rater_count
    old_ratings_since_restriction = profile.ratings_since_restriction

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=RATING_WINDOW_DAYS)
    # 먼저 rater별 최근 3개만 남긴 다음 전체 최근 20개를 취한다. 전체에 먼저
    # LIMIT을 걸면 한 요청자가 슬롯을 독점해 다른 요청자의 신호가 사라진다.
    ranked_ratings = (
        select(
            ResponseQualityRating.id.label("rating_id"),
            ResponseQualityRating.created_at.label("rating_created_at"),
            func.row_number()
            .over(
                partition_by=ResponseQualityRating.rater_id,
                order_by=(
                    ResponseQualityRating.created_at.desc(),
                    ResponseQualityRating.id.desc(),
                ),
            )
            .label("rater_rank"),
        )
        .join(Response, Response.id == ResponseQualityRating.response_id)
        .where(
            Response.responder_id == user_id,
            ResponseQualityRating.status == QualityRatingStatus.active,
            ResponseQualityRating.created_at >= cutoff,
        )
        .subquery()
    )
    ratings = list(
        db.scalars(
            select(ResponseQualityRating)
            .join(
                ranked_ratings,
                ranked_ratings.c.rating_id == ResponseQualityRating.id,
            )
            .where(ranked_ratings.c.rater_rank <= MAX_RATINGS_PER_RATER)
            .order_by(
                ranked_ratings.c.rating_created_at.desc(),
                ResponseQualityRating.id.desc(),
            )
            .limit(MAX_RECENT_RATINGS)
        )
    )

    grouped: dict[int, list[int]] = defaultdict(list)
    for rating in ratings:
        if len(grouped[rating.rater_id]) < MAX_RATINGS_PER_RATER:
            grouped[rating.rater_id].append(rating.score)
    rater_averages = [sum(values) / len(values) for values in grouped.values()]
    quality_score = (
        PRIOR_WEIGHT * PRIOR_MEAN + sum(rater_averages)
    ) / (PRIOR_WEIGHT + len(rater_averages))

    recovery_ratings = (
        [r for r in ratings if r.created_at >= profile.restricted_at]
        if profile.restricted_at is not None
        else []
    )
    recovery_distinct = len({r.rater_id for r in recovery_ratings})
    new_state = _next_state(
        current=old_state,
        score=quality_score,
        rating_count=len(ratings),
        distinct_rater_count=len(grouped),
        recovery_rating_count=len(recovery_ratings),
        recovery_distinct_raters=recovery_distinct,
    )

    if new_state == ReputationState.restricted and old_state != new_state:
        profile.restricted_at = now
        recovery_ratings = []
    elif old_state == ReputationState.restricted and new_state != old_state:
        profile.restricted_at = None
        recovery_ratings = []

    profile.state = new_state
    profile.quality_score = round(quality_score, 2)
    profile.rating_count = len(ratings)
    profile.distinct_rater_count = len(grouped)
    profile.ratings_since_restriction = len(recovery_ratings)
    profile.evaluated_at = now
    profile.version += 1

    material_change = (
        old_state != new_state
        or old_score != round(quality_score, 2)
        or old_rating_count != len(ratings)
        or old_distinct_rater_count != len(grouped)
        or old_ratings_since_restriction != len(recovery_ratings)
    )
    # /me 조회나 요청 등록 직전의 시간 경과 재계산은 감사 로그를 매번
    # 부풀리지 않는다. 새 평가 또는 실제 상태/점수 변화만 이벤트로 남긴다.
    if trigger_rating_id is not None or material_change:
        if old_state == ReputationState.restricted and new_state != old_state:
            kind = "recovered"
        elif old_state != new_state:
            kind = "state_changed"
        else:
            kind = "rating_evaluated"
        db.add(
            ReputationEvent(
                user_id=user_id,
                rating_id=trigger_rating_id,
                from_state=old_state,
                to_state=new_state,
                kind=kind,
                score_snapshot=round(quality_score, 2),
            )
        )
    db.flush()
    return profile


def submission_block_reason(db: Session, *, user_id: int) -> str | None:
    """기능 플래그가 켜진 경우 새 요청 등록 제한 사유를 반환한다."""
    if not getattr(settings, "reputation_enforcement_enabled", False):
        return None
    profile = db.get(ReputationProfile, user_id)
    if profile is not None:
        # 180일 창을 벗어난 평가와 void/disputed 상태 변경을 새 평가 없이도
        # 집행 직전에 반영한다. 호출자의 요청 생성 트랜잭션 안에서 수행된다.
        profile = recalculate_profile(db, user_id=user_id)
    if profile is None:
        return None
    if profile.state == ReputationState.restricted:
        return (
            "응답 품질 점수가 회복될 때까지 새 피드백 요청 등록이 제한됩니다. "
            "다른 서비스를 구체적으로 리뷰해 평판을 회복해주세요."
        )
    if profile.state == ReputationState.suspended:
        return "현재 계정은 새 피드백 요청을 등록할 수 없습니다."
    return None


def profile_summary(db: Session, *, user_id: int) -> dict[str, object]:
    """마이페이지에 노출할 비공개 평판 요약."""
    profile = db.get(ReputationProfile, user_id)
    if profile is not None:
        # 마이페이지에서도 시간 경과로 180일 창에서 빠진 평가를 즉시 반영한다.
        profile = recalculate_profile(db, user_id=user_id)
        db.commit()
    state = profile.state if profile else ReputationState.provisional
    score = float(profile.quality_score) if profile else PRIOR_MEAN
    count = profile.rating_count if profile else 0
    distinct_count = profile.distinct_rater_count if profile else 0
    enforcement_enabled = getattr(settings, "reputation_enforcement_enabled", False)
    return {
        "state": state.value,
        "state_label": REPUTATION_STATE_LABELS[state],
        "quality_score": round(score, 2),
        "rating_count": count,
        "distinct_rater_count": distinct_count,
        "ratings_needed": max(0, MIN_RATINGS_FOR_STATE - count),
        "enforcement_enabled": enforcement_enabled,
        "can_submit": not (
            enforcement_enabled
            and state in (ReputationState.restricted, ReputationState.suspended)
        ),
    }


def recent_low_feedback(
    db: Session, *, user_id: int, limit: int = 5
) -> list[ResponseQualityRating]:
    """리뷰어 본인에게만 보여줄 최근 저품질 평가와 개선 근거."""
    return list(
        db.scalars(
            select(ResponseQualityRating)
            .join(Response, Response.id == ResponseQualityRating.response_id)
            .options(
                joinedload(ResponseQualityRating.response).joinedload(
                    Response.submission
                )
            )
            .where(
                Response.responder_id == user_id,
                ResponseQualityRating.status == QualityRatingStatus.active,
                ResponseQualityRating.score <= 2,
            )
            .order_by(
                ResponseQualityRating.created_at.desc(),
                ResponseQualityRating.id.desc(),
            )
            .limit(max(1, min(limit, 20)))
        )
    )
