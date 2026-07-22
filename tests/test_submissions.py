import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    Submission,
    SubmissionPreview,
    SubmissionStatus,
    VibesLedger,
    VibesReason,
)
from app.services import submissions as submission_service
from app.services.submissions import SubmissionError
from app.services.vibes import InsufficientVibesError


def test_요청_등록_시_날개_3개_차감(db, make_user):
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
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    assert preview.status == "pending"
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


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://localhost:8000",
        "https://127.0.0.1/admin",
        "https://10.0.0.1",
        "https://[::1]/",
        "https://127.1/admin",
        "https://0x7f000001/admin",
        "https://Postgres/admin",
        "https://user:password@example.com",
        "https://service.internal",
        "https://example.com:8443",
        "https://example.com:99999",
        "https://example.com/line\nbreak",
    ],
)
def test_비공개_또는_위험한_URL_거부(db, make_user, url):
    user = make_user(balance=3)

    with pytest.raises(SubmissionError):
        submission_service.create_submission(
            db,
            requester=user,
            url=url,
            title="제목",
            description="설명",
        )
    db.rollback()

    assert db.scalar(select(Submission)) is None
    db.refresh(user)
    assert user.vibes_balance == 3


def test_설명_5000자_초과_거부(db, make_user):
    user = make_user(balance=3)

    with pytest.raises(SubmissionError, match="5,000자"):
        submission_service.create_submission(
            db,
            requester=user,
            url="https://example.com",
            title="제목",
            description="가" * 5_001,
        )
    db.rollback()

    assert db.scalar(select(Submission)) is None
    db.refresh(user)
    assert user.vibes_balance == 3


def test_응답_필요_수는_DB에서도_3으로_고정한다(db, make_user):
    requester = make_user(balance=0)
    db.add(
        Submission(
            requester_id=requester.id,
            url="https://example.com",
            title="잘못된 응답 수",
            description="고정 3건 규칙을 DB에서도 검증합니다.",
            responses_needed=2,
        )
    )

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
