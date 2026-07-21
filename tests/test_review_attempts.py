from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Response, ReviewAttempt, VibesLedger, VibesReason
from app.services import review_attempts
from app.services import submissions as submission_service
from app.services.submissions import SubmissionError


def _submission(db, make_user, index: int = 1):
    requester = make_user(balance=3)
    return submission_service.create_submission(
        db,
        requester=requester,
        url=f"https://example.com/review/{index}",
        title=f"리뷰 확인 서비스 {index}",
        description="서비스를 실제로 확인한 뒤 응답하는 흐름을 검증합니다.",
    )


def _answers(index: int = 1) -> dict[str, object]:
    contexts = [
        "팀 회고 기록을 분류하고 동료와 공유하는 흐름",
        "반려동물 건강 기록과 동물병원 예약을 연결하는 흐름",
        "냉장고 재료를 확인하고 오늘의 요리를 추천받는 흐름",
        "러닝 경로와 심박 기록을 비교해 훈련을 계획하는 흐름",
        "독서 메모를 주제별로 묶고 인용문을 검색하는 흐름",
        "여행 일정을 지도에 배치하고 동행자와 편집하는 흐름",
        "구독 서비스 지출을 분류하고 해지 시점을 알리는 흐름",
        "온라인 강의 진도를 기록하고 복습 문제를 푸는 흐름",
        "중고 물품 사진을 등록하고 안전 거래를 예약하는 흐름",
        "식물의 물주기와 성장 사진을 날짜별로 관리하는 흐름",
        "개발 배포 상태를 확인하고 장애 기록을 공유하는 흐름",
        "아이의 등하원 일정과 준비물을 보호자가 확인하는 흐름",
        "지역 행사 일정을 저장하고 친구를 초대하는 흐름",
    ]
    context = contexts[(index - 1) % len(contexts)]
    return {
        "answer_1": (
            f"이 서비스는 첫 화면에서 {context}을 제공하고, "
            "완료한 결과를 다시 확인할 수 있는 도구로 이해했습니다."
        ),
        "score": 4,
        "reason_text": (
            f"{context}의 시작 버튼과 완료 상태가 구체적으로 보여서 "
            "다음 행동을 망설이지 않고 선택할 수 있었습니다."
        ),
        "price_opinion": None,
    }


def test_서비스_링크를_열지_않으면_응답할_수_없다(db, make_user):
    submission = _submission(db, make_user)
    responder = make_user(balance=0)
    now = datetime.now(UTC)
    attempt = review_attempts.get_or_create_attempt(
        db,
        submission_id=submission.id,
        reviewer_id=responder.id,
        now=now,
    )

    with pytest.raises(SubmissionError, match="서비스 링크"):
        submission_service.submit_response(
            db,
            submission_id=submission.id,
            responder=responder,
            review_attempt_id=attempt.id,
            now=now + timedelta(minutes=1),
            **_answers(),
        )
    db.rollback()

    assert db.scalar(select(Response.id)) is None
    db.refresh(responder)
    assert responder.vibes_balance == 0


def test_동시_응답_폼_조회도_열린_리뷰_세션은_하나만_생성한다(db, make_user):
    submission = _submission(db, make_user)
    responder = make_user(balance=0)
    barrier = Barrier(2)

    def open_form_attempt():
        with SessionLocal() as session:
            barrier.wait()
            attempt = review_attempts.get_or_create_attempt(
                session,
                submission_id=submission.id,
                reviewer_id=responder.id,
            )
            session.commit()
            return attempt.id

    with ThreadPoolExecutor(max_workers=2) as executor:
        attempt_ids = list(executor.map(lambda _: open_form_attempt(), range(2)))

    assert len(set(attempt_ids)) == 1
    assert (
        db.scalar(
            select(func.count())
            .select_from(ReviewAttempt)
            .where(
                ReviewAttempt.submission_id == submission.id,
                ReviewAttempt.reviewer_id == responder.id,
                ReviewAttempt.submitted_response_id.is_(None),
            )
        )
        == 1
    )


def test_최소_확인_시간_전에는_거부하고_45초_후에는_보상한다(db, make_user):
    submission = _submission(db, make_user)
    responder = make_user(balance=0)
    opened_at = datetime.now(UTC)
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
    db.commit()

    with pytest.raises(SubmissionError, match="초 뒤"):
        submission_service.submit_response(
            db,
            submission_id=submission.id,
            responder=responder,
            review_attempt_id=attempt.id,
            now=opened_at + timedelta(seconds=10),
            **_answers(),
        )
    db.rollback()

    response = submission_service.submit_response(
        db,
        submission_id=submission.id,
        responder=responder,
        review_attempt_id=attempt.id,
        now=opened_at + timedelta(seconds=46),
        **_answers(),
    )

    db.refresh(attempt)
    db.refresh(responder)
    assert attempt.submitted_response_id == response.id
    assert responder.vibes_balance == 1


def test_서비스_링크_재방문은_최초_시각을_리셋하지_않는다(db, make_user):
    submission = _submission(db, make_user)
    responder = make_user(balance=0)
    first_open = datetime.now(UTC)
    attempt = review_attempts.get_or_create_attempt(
        db,
        submission_id=submission.id,
        reviewer_id=responder.id,
        now=first_open,
    )

    review_attempts.mark_target_opened(
        db,
        attempt_id=attempt.id,
        submission_id=submission.id,
        reviewer_id=responder.id,
        now=first_open,
    )
    review_attempts.mark_target_opened(
        db,
        attempt_id=attempt.id,
        submission_id=submission.id,
        reviewer_id=responder.id,
        now=first_open + timedelta(seconds=30),
    )

    assert attempt.target_opened_at == first_open


def test_다른_사용자의_리뷰_세션은_사용할_수_없다(db, make_user):
    submission = _submission(db, make_user)
    owner = make_user(balance=0)
    stranger = make_user(balance=0)
    opened_at = datetime.now(UTC) - timedelta(minutes=1)
    attempt = review_attempts.get_or_create_attempt(
        db,
        submission_id=submission.id,
        reviewer_id=owner.id,
        now=opened_at,
    )
    review_attempts.mark_target_opened(
        db,
        attempt_id=attempt.id,
        submission_id=submission.id,
        reviewer_id=owner.id,
        now=opened_at,
    )

    with pytest.raises(SubmissionError, match="리뷰 세션"):
        submission_service.submit_response(
            db,
            submission_id=submission.id,
            responder=stranger,
            review_attempt_id=attempt.id,
            **_answers(),
        )
    db.rollback()


def test_24시간_응답_보상은_12건으로_제한한다(db, make_user):
    responder = make_user(balance=0)
    base_time = datetime.now(UTC)

    for index in range(1, 14):
        submission = _submission(db, make_user, index)
        opened_at = base_time - timedelta(minutes=1)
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
        if index == 13:
            with pytest.raises(SubmissionError, match="보상 한도"):
                submission_service.submit_response(
                    db,
                    submission_id=submission.id,
                    responder=responder,
                    review_attempt_id=attempt.id,
                    now=base_time,
                    **_answers(index),
                )
            db.rollback()
        else:
            submission_service.submit_response(
                db,
                submission_id=submission.id,
                responder=responder,
                review_attempt_id=attempt.id,
                now=base_time,
                **_answers(index),
            )

    db.refresh(responder)
    assert responder.vibes_balance == 12
    assert db.scalar(select(func.count()).select_from(Response)) == 12
    assert db.scalar(
        select(func.count())
        .select_from(VibesLedger)
        .where(
            VibesLedger.user_id == responder.id,
            VibesLedger.reason == VibesReason.response_reward,
        )
    ) == 12
