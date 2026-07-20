import pytest
from sqlalchemy import select

from app.models import Response, SubmissionStatus, VibesLedger, VibesReason
from app.services import submissions as submission_service
from app.services.submissions import SubmissionError

VALID_ANSWER_1 = "메모와 회고를 이어주는 기록 서비스로 이해했습니다."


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
    kwargs = {
        "answer_1": VALID_ANSWER_1,
        "score": 4,
        "reason_text": "컨셉이 명확해서 흥미로웠습니다.",
        "price_opinion": None,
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


def test_15자_미만_답변_거부(db, make_user):
    _, submission = _make_submission(db, make_user)
    responder = make_user(balance=0)

    # 공백으로 길이를 부풀린 답변도 거부되어야 한다.
    with pytest.raises(SubmissionError):
        _respond(db, submission, responder, answer_1="좋 아 요  정 말 좋 아 요")
    db.rollback()

    assert db.scalar(select(Response)) is None
    db.refresh(responder)
    assert responder.vibes_balance == 0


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
