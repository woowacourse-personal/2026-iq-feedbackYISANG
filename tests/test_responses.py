import pytest
from datetime import UTC, datetime, timedelta
from sqlalchemy import select

from app.models import Response, SubmissionStatus, VibesLedger, VibesReason
from app.services import submissions as submission_service
from app.services import review_attempts
from app.services.submissions import SubmissionError

VALID_ANSWER_1 = (
    "메모와 회고를 날짜별로 연결하고 검색과 공유까지 지원하는 "
    "개인 기록 서비스로 이해했습니다."
)
VALID_REASON = (
    "첫 화면에서 기록 흐름과 검색 기능의 쓰임이 구체적으로 보여 "
    "흥미로웠습니다."
)


def _make_submission(db, make_user):
    requester = make_user(balance=3)
    submission = submission_service.create_submission(
        db,
        requester=requester,
        url="https://example.com",
        title="테스트 서비스",
        description="첫인상 피드백 부탁드립니다.",
    )
    return requester, submission


def _respond(db, submission, responder, **overrides):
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
    kwargs = {
        "answer_1": VALID_ANSWER_1,
        "score": 4,
        "reason_text": VALID_REASON,
        "price_opinion": None,
        "review_attempt_id": attempt.id,
    }
    kwargs.update(overrides)
    return submission_service.submit_response(
        db, submission_id=submission.id, responder=responder, **kwargs
    )


def test_응답_시_Vibes_1_적립과_collecting_전환(db, make_user):
    _, submission = _make_submission(db, make_user)
    responder = make_user(balance=0)

    response = _respond(db, submission, responder)

    db.refresh(responder)
    assert responder.vibes_balance == 1
    reward = db.scalar(
        select(VibesLedger).where(
            VibesLedger.user_id == responder.id,
            VibesLedger.reason == VibesReason.response_reward,
        )
    )
    assert reward is not None and reward.delta == 1 and reward.ref_id == response.id
    db.refresh(submission)
    assert submission.status == SubmissionStatus.collecting


def test_30자_미만_답변_거부(db, make_user):
    _, submission = _make_submission(db, make_user)
    responder = make_user(balance=0)

    # 공백으로 길이를 부풀린 답변도 거부되어야 한다.
    with pytest.raises(SubmissionError):
        _respond(db, submission, responder, answer_1="좋 아 요  정 말 좋 아 요")
    db.rollback()

    assert db.scalar(select(Response)) is None
    db.refresh(responder)
    assert responder.vibes_balance == 0


def test_2번_이유_20자_미만_거부(db, make_user):
    _, submission = _make_submission(db, make_user)
    responder = make_user(balance=0)

    with pytest.raises(SubmissionError, match="20자"):
        _respond(db, submission, responder, reason_text="그냥 좋아 보입니다")
    db.rollback()

    assert db.scalar(select(Response)) is None
    db.refresh(responder)
    assert responder.vibes_balance == 0


def test_같은_리뷰어의_정규화된_복사_답변_차단(db, make_user):
    _, first_submission = _make_submission(db, make_user)
    responder = make_user(balance=0)
    _respond(db, first_submission, responder)

    _, second_submission = _make_submission(db, make_user)
    with pytest.raises(SubmissionError, match="이전에 제출한 답변과 내용이 같습니다"):
        _respond(
            db,
            second_submission,
            responder,
            answer_1=VALID_ANSWER_1.replace(" ", "   ") + "!!",
            reason_text=VALID_REASON.replace(" ", "\n") + "...",
        )
    db.rollback()

    assert len(db.scalars(select(Response.id)).all()) == 1
    db.refresh(responder)
    assert responder.vibes_balance == 1


def test_같은_템플릿에_글자_두개만_붙인_답변도_차단(db, make_user):
    _, first_submission = _make_submission(db, make_user)
    responder = make_user(balance=0)
    _respond(db, first_submission, responder)

    _, second_submission = _make_submission(db, make_user)
    with pytest.raises(SubmissionError, match="글자 몇 개만 바꾼"):
        _respond(
            db,
            second_submission,
            responder,
            answer_1=VALID_ANSWER_1 + "일",
            reason_text=VALID_REASON + "이",
        )
    db.rollback()

    assert len(db.scalars(select(Response.id)).all()) == 1
    db.refresh(responder)
    assert responder.vibes_balance == 1


def test_실제_주제와_근거가_다른_답변은_허용(db, make_user):
    _, first_submission = _make_submission(db, make_user)
    responder = make_user(balance=0)
    _respond(db, first_submission, responder)

    _, second_submission = _make_submission(db, make_user)
    second = _respond(
        db,
        second_submission,
        responder,
        answer_1=(
            "반려동물의 예방접종 기록을 날짜별로 관리하고 주변 동물병원 예약까지 "
            "연결해주는 보호자용 건강 서비스로 이해했습니다."
        ),
        reason_text=(
            "예방접종 예정일과 병원 예약 버튼이 한 화면에 연결되어 다음 행동을 "
            "바로 선택할 수 있다는 점이 유용했습니다."
        ),
    )

    assert second.submission_id == second_submission.id
    assert len(db.scalars(select(Response.id)).all()) == 2


def test_중복_응답_차단(db, make_user):
    _, submission = _make_submission(db, make_user)
    responder = make_user(balance=0)

    _respond(db, submission, responder)
    with pytest.raises(SubmissionError):
        _respond(db, submission, responder)
    db.rollback()

    count = db.scalar(select(Response).where(Response.responder_id == responder.id))
    assert count is not None  # 첫 응답만 존재
    assert (
        len(db.scalars(select(Response.id)).all()) == 1
    ), "응답은 한 건만 저장되어야 한다"
    db.refresh(responder)
    assert responder.vibes_balance == 1


def test_본인_요청_응답_불가(db, make_user):
    requester, submission = _make_submission(db, make_user)

    with pytest.raises(SubmissionError):
        _respond(db, submission, requester)
    db.rollback()
    assert db.scalar(select(Response)) is None


def test_응답_3건_도착_시_completed_전환과_4번째_거부(db, make_user):
    _, submission = _make_submission(db, make_user)
    responders = [make_user(balance=0) for _ in range(4)]

    for responder in responders[:3]:
        _respond(db, submission, responder)

    db.refresh(submission)
    assert submission.status == SubmissionStatus.completed

    with pytest.raises(SubmissionError):
        _respond(db, submission, responders[3])
    db.rollback()

    assert len(db.scalars(select(Response.id)).all()) == 3
    db.refresh(responders[3])
    assert responders[3].vibes_balance == 0
