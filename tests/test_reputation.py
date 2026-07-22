import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database import SessionLocal
from app.dependencies import account_reputation_context, get_current_user
from app.main import app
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
    VibesLedger,
    VibesReason,
)
from app.services import reputation
from app.services import review_attempts
from app.services import submissions as submission_service
from app.services.reputation import (
    DuplicateRatingError,
    RatingError,
    RatingPermissionError,
)
from app.services.submissions import SubmissionError

LOW_QUALITY_COMMENT = (
    "어떤 화면이나 기능을 확인했는지 구체적인 근거가 전혀 보이지 않는 답변입니다."
)
REVIEW_CONTEXTS = [
    "팀 회고 기록을 주제별로 분류하고 공유하는 과정",
    "반려동물 예방접종 기록과 병원 예약을 연결하는 과정",
    "냉장고 재료로 오늘의 요리를 추천받는 과정",
    "러닝 경로와 심박 기록을 비교해 훈련하는 과정",
    "독서 메모와 인용문을 주제별로 검색하는 과정",
    "여행 일정을 지도에 배치하고 함께 편집하는 과정",
    "구독 서비스 지출과 해지 시점을 확인하는 과정",
    "온라인 강의 진도와 복습 문제를 관리하는 과정",
    "식물의 물주기와 성장 사진을 기록하는 과정",
    "개발 배포 상태와 장애 기록을 팀에 공유하는 과정",
]


def _create_response(db, make_user, responder, index: int):
    requester = make_user(balance=3)
    submission = submission_service.create_submission(
        db,
        requester=requester,
        url=f"https://example.com/build/{index}",
        title=f"테스트 서비스 {index}",
        description="응답 품질 평판 테스트를 위한 피드백 요청입니다.",
    )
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
    context = REVIEW_CONTEXTS[(index - 1) % len(REVIEW_CONTEXTS)]
    response = submission_service.submit_response(
        db,
        submission_id=submission.id,
        responder=responder,
        answer_1=(
            f"이 서비스는 첫 화면에서 {context}을 제공하고 완료한 결과를 "
            "다시 확인할 수 있는 도구로 이해했습니다."
        ),
        score=4,
        reason_text=(
            f"{context}의 시작 버튼과 완료 상태가 구체적으로 드러나서 "
            "다음 행동을 망설이지 않고 선택할 수 있었습니다."
        ),
        price_opinion=None,
        review_attempt_id=attempt.id,
    )
    return requester, submission, response


def _rate_low(db, *, requester, submission, response):
    return reputation.rate_response(
        db,
        submission_id=submission.id,
        response_id=response.id,
        rater=requester,
        score=1,
        reason_code=QualityReason.generic.value,
        comment=LOW_QUALITY_COMMENT,
    )


def test_이전_앱처럼_fingerprint를_생략해도_DB_default로_응답을_저장한다(
    db, make_user
):
    requester = make_user(balance=3)
    responder = make_user(balance=0)
    submission = submission_service.create_submission(
        db,
        requester=requester,
        url="https://example.com/legacy-response",
        title="이전 앱 호환 응답",
        description="pre-deploy 동안 이전 앱의 INSERT가 계속 동작해야 합니다.",
    )
    legacy_response = Response(
        submission_id=submission.id,
        responder_id=responder.id,
        answer_1_understanding="이전 앱은 fingerprint 컬럼 자체를 알지 못하는 상태입니다.",
        answer_2_interest_score=4,
        answer_2_reason="DB 기본값이 임시 식별자를 안전하게 생성하는지 확인합니다.",
        answer_3_price_sensitivity=None,
    )
    db.add(legacy_response)
    db.commit()

    db.refresh(legacy_response)
    assert len(legacy_response.content_fingerprint) == 32


def test_요청자만_응답_품질을_평가할_수_있다(db, make_user):
    responder = make_user(balance=0)
    requester, submission, response = _create_response(db, make_user, responder, 1)
    stranger = make_user(balance=0)

    with pytest.raises(RatingPermissionError):
        reputation.rate_response(
            db,
            submission_id=submission.id,
            response_id=response.id,
            rater=stranger,
            score=4,
            reason_code=QualityReason.specific.value,
            comment="화면을 구체적으로 짚어준 유용한 피드백이었습니다.",
        )
    db.rollback()

    assert db.scalar(select(ResponseQualityRating)) is None
    assert requester.id != stranger.id


def test_낮은_점수는_사유와_20자_설명이_필수다(db, make_user):
    responder = make_user(balance=0)
    requester, submission, response = _create_response(db, make_user, responder, 1)

    with pytest.raises(RatingError, match="20자"):
        reputation.rate_response(
            db,
            submission_id=submission.id,
            response_id=response.id,
            rater=requester,
            score=2,
            reason_code=QualityReason.generic.value,
            comment="너무 일반적이에요",
        )
    db.rollback()

    rating = _rate_low(
        db, requester=requester, submission=submission, response=response
    )
    assert rating.score == 1
    assert rating.reason_code == QualityReason.generic


def test_응답당_품질_평가는_한_번이고_보상_원장은_바뀌지_않는다(db, make_user):
    responder = make_user(balance=0)
    requester, submission, response = _create_response(db, make_user, responder, 1)
    reward_count_before = db.scalar(
        select(func.count())
        .select_from(VibesLedger)
        .where(
            VibesLedger.user_id == responder.id,
            VibesLedger.reason == VibesReason.response_reward,
        )
    )
    balance_before = responder.vibes_balance

    reputation.rate_response(
        db,
        submission_id=submission.id,
        response_id=response.id,
        rater=requester,
        score=5,
        reason_code=QualityReason.actionable.value,
        comment="개선할 화면과 행동을 구체적으로 짚어 바로 적용할 수 있었습니다.",
    )
    with pytest.raises(DuplicateRatingError):
        reputation.rate_response(
            db,
            submission_id=submission.id,
            response_id=response.id,
            rater=requester,
            score=4,
            reason_code="",
            comment="",
        )
    db.rollback()

    assert db.scalar(select(func.count()).select_from(ResponseQualityRating)) == 1
    assert (
        db.scalar(
            select(func.count())
            .select_from(VibesLedger)
            .where(
                VibesLedger.user_id == responder.id,
                VibesLedger.reason == VibesReason.response_reward,
            )
        )
        == reward_count_before
    )
    db.refresh(responder)
    assert responder.vibes_balance == balance_before


def test_최소_표본_전에는_provisional_상태다(db, make_user):
    responder = make_user(balance=0)
    requester, submission, response = _create_response(db, make_user, responder, 1)

    reputation.rate_response(
        db,
        submission_id=submission.id,
        response_id=response.id,
        rater=requester,
        score=1,
        reason_code=QualityReason.generic.value,
        comment="서비스 사용 장면을 짚지 않아 개선에 활용할 구체적인 근거가 부족합니다.",
    )

    profile = db.get(ReputationProfile, responder.id)
    assert profile is not None
    assert profile.state == ReputationState.provisional
    assert profile.rating_count == 1


def test_계정_메뉴는_표본_전_기본점수를_숨기고_활성화된_점수만_보인다():
    provisional = account_reputation_context(
        state=ReputationState.provisional,
        quality_score=3.5,
    )
    healthy = account_reputation_context(
        state=ReputationState.healthy,
        quality_score=4.25,
    )

    assert provisional == {
        "state": "provisional",
        "label": "평가 수집 중",
        "score": None,
    }
    assert healthy == {
        "state": "healthy",
        "label": "좋은 신호",
        "score": "4.2",
    }


def test_낮은_평판은_새_요청만_제한하고_shadow_mode에서는_집행하지_않는다(
    db, make_user, monkeypatch
):
    responder = make_user(balance=0)
    for index in range(1, 6):
        requester, submission, response = _create_response(
            db, make_user, responder, index
        )
        _rate_low(
            db, requester=requester, submission=submission, response=response
        )

    profile = db.get(ReputationProfile, responder.id)
    assert profile is not None
    assert profile.state == ReputationState.restricted
    assert float(profile.quality_score) < 2.8
    assert reputation.submission_block_reason(db, user_id=responder.id) is None

    monkeypatch.setattr(
        reputation.settings, "reputation_enforcement_enabled", True
    )
    balance_before = responder.vibes_balance
    ledger_count_before = db.scalar(
        select(func.count()).select_from(VibesLedger).where(
            VibesLedger.user_id == responder.id
        )
    )
    with pytest.raises(SubmissionError, match="제한"):
        submission_service.create_submission(
            db,
            requester=responder,
            url="https://example.com/my-build",
            title="제한 상태의 새 요청",
            description="이 요청은 생성되거나 차감되면 안 됩니다.",
        )
    db.rollback()

    db.refresh(responder)
    assert responder.vibes_balance == balance_before
    assert (
        db.scalar(
            select(func.count()).select_from(VibesLedger).where(
                VibesLedger.user_id == responder.id
            )
        )
        == ledger_count_before
    )
    assert db.scalar(
        select(Submission.id).where(Submission.requester_id == responder.id)
    ) is None


def test_제한_후_새_평가와_점수_조건을_모두_충족하면_회복한다(db, make_user):
    responder = make_user(balance=0)
    for index in range(1, 6):
        requester, submission, response = _create_response(
            db, make_user, responder, index
        )
        _rate_low(
            db, requester=requester, submission=submission, response=response
        )
    assert db.get(ReputationProfile, responder.id).state == ReputationState.restricted

    # 최소 3건/2명뿐 아니라 전체 보정 점수 3.1도 넘어야 한다. 기존 저평가를
    # 유지한 이 사례에서는 서로 다른 요청자의 좋은 평가 5건이 필요하다.
    for index in range(6, 11):
        requester, submission, response = _create_response(
            db, make_user, responder, index
        )
        reputation.rate_response(
            db,
            submission_id=submission.id,
            response_id=response.id,
            rater=requester,
            score=5,
            reason_code=QualityReason.actionable.value,
            comment="실제 화면의 문제와 개선 방향을 함께 적어 바로 실행에 옮길 수 있었습니다.",
        )

    profile = db.get(ReputationProfile, responder.id)
    assert profile.state == ReputationState.watch
    assert profile.restricted_at is None
    assert db.scalar(
        select(ReputationEvent.id).where(
            ReputationEvent.user_id == responder.id,
            ReputationEvent.kind == "recovered",
        )
    ) is not None


def test_180일이_지난_평가는_집행_직전_재계산되어_제한에서_빠진다(
    db, make_user, monkeypatch
):
    responder = make_user(balance=0)
    ratings = []
    for index in range(1, 6):
        requester, submission, response = _create_response(
            db, make_user, responder, index
        )
        ratings.append(
            _rate_low(
                db, requester=requester, submission=submission, response=response
            )
        )
    assert db.get(ReputationProfile, responder.id).state == ReputationState.restricted

    expired_at = datetime.now(UTC) - timedelta(days=181)
    for rating in ratings:
        rating.created_at = expired_at
    db.commit()
    monkeypatch.setattr(
        reputation.settings, "reputation_enforcement_enabled", True
    )

    assert reputation.submission_block_reason(db, user_id=responder.id) is None
    profile = db.get(ReputationProfile, responder.id)
    assert profile.state == ReputationState.provisional
    assert profile.rating_count == 0
    assert profile.distinct_rater_count == 0


def test_void된_평가는_새_평가_없이_마이페이지_요약에서_빠진다(db, make_user):
    responder = make_user(balance=0)
    requester, submission, response = _create_response(db, make_user, responder, 1)
    rating = _rate_low(
        db, requester=requester, submission=submission, response=response
    )
    assert db.get(ReputationProfile, responder.id).rating_count == 1

    rating.status = QualityRatingStatus.voided
    db.commit()
    summary = reputation.profile_summary(db, user_id=responder.id)

    assert summary["state"] == ReputationState.provisional.value
    assert summary["rating_count"] == 0
    assert summary["distinct_rater_count"] == 0


def test_낮은_품질_평가_근거는_해당_리뷰어의_마이페이지에만_보인다(
    db, make_user
):
    responder = make_user(balance=0)
    requester, submission, response = _create_response(db, make_user, responder, 1)
    _rate_low(db, requester=requester, submission=submission, response=response)
    stranger = make_user(balance=0)

    def login_as(user_id: int):
        def _logged_in():
            with SessionLocal() as session:
                return session.get(User, user_id)

        app.dependency_overrides[get_current_user] = _logged_in

    try:
        with TestClient(app) as client:
            login_as(responder.id)
            mine = client.get("/me")
            assert mine.status_code == 200
            assert "내 응답에 도착한 개선 메모" in mine.text
            assert LOW_QUALITY_COMMENT in mine.text
            assert submission.title in mine.text
            assert 'class="reputation-card' not in mine.text
            assert "요청과 응답, 날개의 흐름을 한곳에서 확인하세요." not in mine.text
            assert "평가 수집 중" in mine.text

            login_as(stranger.id)
            other = client.get("/me")
            assert other.status_code == 200
            assert LOW_QUALITY_COMMENT not in other.text
    finally:
        app.dependency_overrides.clear()


def _csrf_token(html: str) -> str:
    match = re.search(r'<meta name="csrf-token" content="([^"]+)">', html)
    assert match is not None
    return match.group(1)


def test_결과_페이지에서_품질_평가를_제출할_수_있다(db, make_user):
    responder = make_user(balance=0)
    requester, submission, response = _create_response(db, make_user, responder, 1)

    def _logged_in():
        with SessionLocal() as session:
            return session.get(User, requester.id)

    app.dependency_overrides[get_current_user] = _logged_in
    try:
        with TestClient(app) as client:
            page = client.get(f"/submissions/{submission.id}/result")
            assert page.status_code == 200
            assert "이 피드백은 얼마나 쓸모 있었나요?" in page.text
            token = _csrf_token(page.text)

            result = client.post(
                f"/submissions/{submission.id}/responses/{response.id}/rating",
                data={
                    "quality_score": "4",
                    "quality_reason": QualityReason.specific.value,
                    "quality_comment": "기능과 화면을 구체적으로 짚어준 유용한 피드백입니다.",
                    "csrf_token": token,
                },
                follow_redirects=False,
            )
            assert result.status_code == 303
    finally:
        app.dependency_overrides.clear()

    assert db.scalar(
        select(ResponseQualityRating.id).where(
            ResponseQualityRating.response_id == response.id
        )
    ) is not None
