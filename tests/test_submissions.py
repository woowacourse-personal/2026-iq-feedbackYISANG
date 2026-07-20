import pytest
from sqlalchemy import select

from app.models import Submission, SubmissionStatus, VibesLedger, VibesReason
from app.services import submissions as submission_service
from app.services.submissions import SubmissionError
from app.services.vibes import InsufficientVibesError


def test_요청_등록_시_Vibes_3_차감(db, make_user):
    user = make_user(balance=3)

    submission = submission_service.create_submission(
        db,
        requester=user,
        url="https://example.com",
        title="내 사이드 프로젝트",
        description="첫인상 피드백 부탁드립니다.",
    )

    assert submission.status == SubmissionStatus.pending
    assert submission.responses_needed == 3
    db.refresh(user)
    assert user.vibes_balance == 0
    cost_entry = db.scalar(
        select(VibesLedger).where(
            VibesLedger.user_id == user.id,
            VibesLedger.reason == VibesReason.submission_cost,
        )
    )
    assert cost_entry is not None
    assert cost_entry.delta == -3
    assert cost_entry.ref_id == submission.id


def test_잔액_부족_시_요청_등록_불가(db, make_user):
    user = make_user(balance=0)

    with pytest.raises(InsufficientVibesError):
        submission_service.create_submission(
            db,
            requester=user,
            url="https://example.com",
            title="제목",
            description="설명",
        )
    db.rollback()

    # 요청도 생성되지 않고 잔액도 음수가 되지 않는다.
    assert db.scalar(select(Submission)) is None
    db.refresh(user)
    assert user.vibes_balance == 0


def test_잘못된_URL_거부(db, make_user):
    user = make_user(balance=3)

    with pytest.raises(SubmissionError):
        submission_service.create_submission(
            db,
            requester=user,
            url="example.com",
            title="제목",
            description="설명",
        )
    db.rollback()
    db.refresh(user)
    assert user.vibes_balance == 3
