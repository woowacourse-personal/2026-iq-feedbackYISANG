from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Submission, SubmissionStatus, VibesLedger, VibesReason
from app.services import expiration
from app.services import review_attempts
from app.services import submissions as submission_service
from app.services.expiration import SubmissionClosureError

VALID_ANSWER_1 = "메모와 회고를 자연스럽게 이어 주고 다시 찾기 쉽게 만드는 기록 서비스로 이해했습니다."
VALID_REASON = "처음 보는 사용자도 핵심 사용 흐름을 바로 이해할 수 있어서 흥미로웠습니다."


def _make_submission(db, make_user):
    requester = make_user(balance=3)
    submission = submission_service.create_submission(
        db,
        requester=requester,
        url="https://example.com",
        title="만료 테스트 서비스",
        description="첫인상 피드백 부탁드립니다.",
    )
    return requester, submission


def _add_responses(db, make_user, submission, count):
    for _ in range(count):
        responder = make_user(balance=0)
        opened_at = datetime.now(UTC) - timedelta(seconds=60)
        attempt = review_attempts.get_or_create_attempt(
            db,
            submission_id=submission.id,
            reviewer_id=responder.id,
            now=opened_at,
        )
        review_attempts.mark_target_opened(
            db,
            attempt_id=attempt.id,
            submission_id=submission.id,
            reviewer_id=responder.id,
            now=opened_at,
        )
        submission_service.submit_response(
            db,
            submission_id=submission.id,
            responder=responder,
            answer_1=VALID_ANSWER_1,
            score=4,
            reason_text=VALID_REASON,
            price_opinion=None,
            review_attempt_id=attempt.id,
        )


@pytest.mark.parametrize(
    ("response_count", "expected_refund"), [(0, 3), (1, 2), (2, 1), (3, 0)]
)
def test_만료_시_미사용_응답_수만큼_부분_환불(
    db, make_user, response_count, expected_refund
):
    requester, submission = _make_submission(db, make_user)
    _add_responses(db, make_user, submission, response_count)
    submission.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()

    result = expiration.expire_submission(db, submission_id=submission.id)

    db.refresh(submission)
    db.refresh(requester)
    if response_count == 3:
        assert result.changed is False
        assert submission.status == SubmissionStatus.completed
    else:
        assert result.changed is True
        assert submission.status == SubmissionStatus.expired
        assert submission.closed_at is not None
    assert result.refund_amount == expected_refund
    assert requester.vibes_balance == expected_refund

    refunds = db.scalars(
        select(VibesLedger).where(
            VibesLedger.reason == VibesReason.submission_refund,
            VibesLedger.ref_id == submission.id,
        )
    ).all()
    assert len(refunds) == (1 if expected_refund else 0)
    if refunds:
        assert refunds[0].delta == expected_refund


def test_만료_재실행은_환불을_중복_지급하지_않음(db, make_user):
    requester, submission = _make_submission(db, make_user)
    _add_responses(db, make_user, submission, 1)
    submission.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()

    first = expiration.expire_submission(db, submission_id=submission.id)
    second = expiration.expire_submission(db, submission_id=submission.id)

    db.refresh(requester)
    assert first.refund_amount == 2
    assert second.changed is False
    assert second.refund_amount == 0
    assert requester.vibes_balance == 2
    assert db.scalar(
        select(func.count())
        .select_from(VibesLedger)
        .where(
            VibesLedger.reason == VibesReason.submission_refund,
            VibesLedger.ref_id == submission.id,
        )
    ) == 1


def test_요청자_취소는_부분_환불되고_다른_사용자는_취소할_수_없음(
    db, make_user
):
    requester, submission = _make_submission(db, make_user)
    _add_responses(db, make_user, submission, 1)
    stranger = make_user(balance=0)

    with pytest.raises(SubmissionClosureError):
        expiration.cancel_submission(
            db, submission_id=submission.id, requester_id=stranger.id
        )
    db.rollback()

    result = expiration.cancel_submission(
        db, submission_id=submission.id, requester_id=requester.id
    )

    db.refresh(requester)
    assert result.changed is True
    assert result.refund_amount == 2
    assert result.submission.status == SubmissionStatus.cancelled
    assert requester.vibes_balance == 2


def test_만료_배치는_기한이_지난_활성_요청만_처리(db, make_user):
    _, due = _make_submission(db, make_user)
    _, future = _make_submission(db, make_user)
    due.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    future.expires_at = datetime.now(UTC) + timedelta(days=1)
    db.commit()

    results = expiration.expire_due_submissions(db)

    assert [result.submission.id for result in results] == [due.id]
    db.refresh(due)
    db.refresh(future)
    assert due.status == SubmissionStatus.expired
    assert future.status == SubmissionStatus.pending


def test_동시_만료도_환불_원장은_한_건만_생성(db, make_user):
    requester, submission = _make_submission(db, make_user)
    submission.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    barrier = Barrier(2)

    def expire_once():
        with SessionLocal() as session:
            barrier.wait()
            return expiration.expire_submission(
                session, submission_id=submission.id
            ).refund_amount

    with ThreadPoolExecutor(max_workers=2) as executor:
        amounts = list(executor.map(lambda _: expire_once(), range(2)))

    db.expire_all()
    assert sorted(amounts) == [0, 3]
    assert db.get(type(requester), requester.id).vibes_balance == 3
    assert db.scalar(
        select(func.count())
        .select_from(VibesLedger)
        .where(
            VibesLedger.reason == VibesReason.submission_refund,
            VibesLedger.ref_id == submission.id,
        )
    ) == 1


def test_새_요청의_기본_만료일은_14일_후(db, make_user):
    before = datetime.now(UTC) + timedelta(days=14)
    _, submission = _make_submission(db, make_user)
    after = datetime.now(UTC) + timedelta(days=14)

    assert before <= submission.expires_at <= after
