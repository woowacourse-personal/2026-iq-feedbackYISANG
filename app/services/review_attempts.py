"""리뷰 시도와 최소 서비스 확인 시간 검증."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.review_attempt import ReviewAttempt
from app.models.user import User

ATTEMPT_TTL = timedelta(hours=2)
MINIMUM_REVIEW_TIME = timedelta(seconds=45)


class ReviewAttemptError(Exception):
    """서비스 확인 절차가 충족되지 않았을 때 발생한다."""


def _now() -> datetime:
    return datetime.now(UTC)


def get_or_create_attempt(
    db: Session,
    *,
    submission_id: int,
    reviewer_id: int,
    now: datetime | None = None,
) -> ReviewAttempt:
    """새로고침에는 기존 미완료 시도를 재사용하고 없으면 생성한다."""
    checked_at = now or _now()
    # 조회-삽입 경쟁을 사용자 행으로 직렬화한다. open attempt는 nullable 컬럼을
    # 조건으로 찾기 때문에 단순 unique constraint만으로 수명 만료까지 함께
    # 표현하기 어렵고, 잠금 없이 두 GET이 동시에 들어오면 두 행이 생길 수 있다.
    db.execute(
        select(User)
        .where(User.id == reviewer_id)
        # SQLAlchemy의 key_share=True는 PostgreSQL에서 FOR NO KEY UPDATE로
        # 컴파일된다. 같은 리뷰어의 병렬 진입은 직렬화하면서, 아래 attempt의
        # reviewer_id FK 삽입이 얻는 KEY SHARE 잠금과는 충돌하지 않는다.
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).scalar_one()
    attempt = db.scalar(
        select(ReviewAttempt)
        .where(
            ReviewAttempt.submission_id == submission_id,
            ReviewAttempt.reviewer_id == reviewer_id,
            ReviewAttempt.submitted_response_id.is_(None),
            ReviewAttempt.expires_at > checked_at,
        )
        .order_by(ReviewAttempt.started_at.desc())
        .limit(1)
    )
    if attempt is None:
        attempt = ReviewAttempt(
            submission_id=submission_id,
            reviewer_id=reviewer_id,
            started_at=checked_at,
            expires_at=checked_at + ATTEMPT_TTL,
        )
        db.add(attempt)
        db.flush()
    return attempt


def _parse_attempt_id(attempt_id: UUID | str) -> UUID:
    try:
        return attempt_id if isinstance(attempt_id, UUID) else UUID(str(attempt_id))
    except (TypeError, ValueError) as exc:
        raise ReviewAttemptError(
            "리뷰 세션을 확인할 수 없습니다. 응답 페이지를 새로고침해주세요."
        ) from exc


def lock_attempt(
    db: Session,
    *,
    attempt_id: UUID | str,
    submission_id: int,
    reviewer_id: int,
) -> ReviewAttempt:
    attempt = db.execute(
        select(ReviewAttempt)
        .where(ReviewAttempt.id == _parse_attempt_id(attempt_id))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if (
        attempt is None
        or attempt.submission_id != submission_id
        or attempt.reviewer_id != reviewer_id
    ):
        raise ReviewAttemptError(
            "리뷰 세션을 확인할 수 없습니다. 응답 페이지를 새로고침해주세요."
        )
    return attempt


def mark_target_opened(
    db: Session,
    *,
    attempt_id: UUID | str,
    submission_id: int,
    reviewer_id: int,
    now: datetime | None = None,
) -> ReviewAttempt:
    """서비스 링크를 처음 연 서버 시각만 기록해 반복 클릭로 타이머를 리셋하지 않는다."""
    checked_at = now or _now()
    attempt = lock_attempt(
        db,
        attempt_id=attempt_id,
        submission_id=submission_id,
        reviewer_id=reviewer_id,
    )
    if attempt.submitted_response_id is not None or attempt.expires_at <= checked_at:
        raise ReviewAttemptError(
            "리뷰 세션이 만료되었습니다. 응답 페이지를 새로고침해주세요."
        )
    if attempt.target_opened_at is None:
        attempt.target_opened_at = checked_at
        db.flush()
    return attempt


def validate_ready(
    attempt: ReviewAttempt, *, now: datetime | None = None
) -> None:
    """응답 저장과 같은 트랜잭션 안에서 링크 방문·최소 확인 시간을 검증한다."""
    checked_at = now or _now()
    if attempt.submitted_response_id is not None:
        raise ReviewAttemptError("이미 완료한 리뷰 세션입니다.")
    if attempt.expires_at <= checked_at:
        raise ReviewAttemptError(
            "리뷰 세션이 만료되었습니다. 응답 페이지를 새로고침해주세요."
        )
    if attempt.target_opened_at is None:
        raise ReviewAttemptError("먼저 서비스 링크를 열어 직접 확인해주세요.")
    remaining = MINIMUM_REVIEW_TIME - (checked_at - attempt.target_opened_at)
    if remaining.total_seconds() > 0:
        seconds = max(1, int(remaining.total_seconds()) + 1)
        raise ReviewAttemptError(
            f"서비스를 조금 더 살펴봐주세요. 약 {seconds}초 뒤 제출할 수 있습니다."
        )
