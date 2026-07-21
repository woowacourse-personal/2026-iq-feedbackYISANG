"""요청 만료·취소와 사용하지 않은 Wings 반환 처리."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Response, Submission, SubmissionStatus, VibesLedger, VibesReason
from app.services import vibes

ACTIVE_STATUSES = (SubmissionStatus.pending, SubmissionStatus.collecting)


class SubmissionClosureError(Exception):
    """요청을 만료하거나 취소할 수 없을 때 발생한다."""


@dataclass(frozen=True, slots=True)
class ClosureResult:
    submission: Submission
    changed: bool
    refund_amount: int


def _now() -> datetime:
    return datetime.now(UTC)


def _lock_submission(db: Session, submission_id: int) -> Submission:
    submission = db.execute(
        select(Submission)
        .where(Submission.id == submission_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if submission is None:
        raise SubmissionClosureError("존재하지 않는 요청입니다.")
    return submission


def _close_locked(
    db: Session,
    *,
    submission: Submission,
    target_status: SubmissionStatus,
    closed_at: datetime,
) -> ClosureResult:
    """이미 잠긴 요청을 닫고 같은 트랜잭션에서 미사용분을 환불한다."""
    if submission.status not in ACTIVE_STATUSES:
        return ClosureResult(submission=submission, changed=False, refund_amount=0)

    response_count = db.scalar(
        select(func.count())
        .select_from(Response)
        .where(Response.submission_id == submission.id)
    )
    purchased_slots = -vibes.SUBMISSION_COST
    refund_amount = max(0, purchased_slots - min(response_count, purchased_slots))

    # 상태 변경과 원장 insert는 호출자의 한 트랜잭션에서 함께 commit된다.
    # partial unique index는 비정상 재호출에도 같은 요청의 환불이 하나만
    # 존재하도록 보장한다.
    existing_refund = db.scalar(
        select(VibesLedger).where(
            VibesLedger.reason == VibesReason.submission_refund,
            VibesLedger.ref_id == submission.id,
        )
    )
    if refund_amount > 0 and existing_refund is None:
        vibes.apply_delta(
            db,
            user_id=submission.requester_id,
            delta=refund_amount,
            reason=VibesReason.submission_refund,
            ref_id=submission.id,
        )

    submission.status = target_status
    submission.closed_at = closed_at
    return ClosureResult(
        submission=submission,
        changed=True,
        refund_amount=refund_amount if existing_refund is None else 0,
    )


def cancel_submission(
    db: Session,
    *,
    submission_id: int,
    requester_id: int,
    now: datetime | None = None,
) -> ClosureResult:
    """요청자가 활성 요청을 취소하고 남은 응답 슬롯만큼 환불받는다."""
    submission = _lock_submission(db, submission_id)
    if submission.requester_id != requester_id:
        raise SubmissionClosureError("요청자 본인만 요청을 취소할 수 있습니다.")
    if submission.status == SubmissionStatus.completed:
        raise SubmissionClosureError("이미 완료된 요청은 취소할 수 없습니다.")

    result = _close_locked(
        db,
        submission=submission,
        target_status=SubmissionStatus.cancelled,
        closed_at=now or _now(),
    )
    db.commit()
    return result


def expire_submission(
    db: Session, *, submission_id: int, now: datetime | None = None
) -> ClosureResult:
    """기한이 지난 요청 하나를 만료하고 미사용분을 환불한다."""
    checked_at = now or _now()
    submission = _lock_submission(db, submission_id)
    result = expire_locked_submission(
        db, submission=submission, now=checked_at
    )
    db.commit()
    return result


def expire_locked_submission(
    db: Session, *, submission: Submission, now: datetime | None = None
) -> ClosureResult:
    """호출자가 잠근 요청이 기한을 넘겼다면 닫는다.

    응답 제출처럼 이미 ``Submission FOR UPDATE``를 획득한 흐름에서 사용한다.
    commit은 호출자 책임이라 응답 생성 여부와 만료·환불이 경쟁하지 않는다.
    """
    checked_at = now or _now()
    if (
        submission.status not in ACTIVE_STATUSES
        or submission.expires_at > checked_at
    ):
        result = ClosureResult(
            submission=submission, changed=False, refund_amount=0
        )
    else:
        result = _close_locked(
            db,
            submission=submission,
            target_status=SubmissionStatus.expired,
            closed_at=checked_at,
        )
    return result


def expire_due_submissions(
    db: Session, *, now: datetime | None = None, limit: int = 100
) -> list[ClosureResult]:
    """기한이 지난 활성 요청을 잠금 충돌 없이 최대 ``limit``건 처리한다."""
    checked_at = now or _now()
    results: list[ClosureResult] = []

    for _ in range(max(0, limit)):
        submission = db.execute(
            select(Submission)
            .where(
                Submission.status.in_(ACTIVE_STATUSES),
                Submission.expires_at <= checked_at,
            )
            .order_by(Submission.expires_at, Submission.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if submission is None:
            db.rollback()
            break

        result = _close_locked(
            db,
            submission=submission,
            target_status=SubmissionStatus.expired,
            closed_at=checked_at,
        )
        db.commit()
        results.append(result)

    return results
