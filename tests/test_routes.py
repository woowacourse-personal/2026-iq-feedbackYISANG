import json
import re
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.dependencies import get_current_user
from app.main import app
from app.models import (
    ReputationProfile,
    ReputationState,
    Response,
    ReviewAttempt,
    SubmissionStatus,
    User,
)
from app.services import review_attempts
from app.services import submissions as submission_service

VALID_ANSWER_1 = (
    "메모와 회고를 날짜별로 연결하고 검색과 공유까지 지원하는 "
    "개인 기록 서비스로 이해했습니다."
)
VALID_REASON = (
    "첫 화면에서 기록 흐름과 검색 기능의 쓰임이 구체적으로 보여 "
    "흥미로웠습니다."
)


class _VisitFlowParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.visit_form: dict[str, str | None] | None = None
        self.visit_link: dict[str, str | None] | None = None
        self.form_actions: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        attributes = dict(attrs)
        if tag == "form":
            action = attributes.get("action") or ""
            self.form_actions.append(action)
            if action.endswith("/visit"):
                self.visit_form = attributes
        elif tag == "a" and attributes.get("id") == "visit-target":
            self.visit_link = attributes


def _csrf_token(html: str) -> str:
    match = re.search(r'<meta name="csrf-token" content="([^"]+)">', html)
    assert match is not None
    return match.group(1)


def _attempt_id(html: str) -> str:
    match = re.search(r'name="attempt_id" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _signed_session_cookie(user_id: int) -> str:
    payload = b64encode(json.dumps({"user_id": user_id}).encode("utf-8"))
    return TimestampSigner(settings.session_secret).sign(payload).decode("utf-8")


def _ready_attempt(db, submission, responder):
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
    return attempt


@pytest.fixture
def client(db):
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def login():
    """의존성 오버라이드로 세션 로그인 상태를 흉내 낸다."""

    def _login(user: User) -> None:
        def _override():
            session = SessionLocal()
            try:
                return session.get(User, user.id)
            finally:
                session.close()

        app.dependency_overrides[get_current_user] = _override

    yield _login
    app.dependency_overrides.clear()


def _create_submission(db, requester, title="테스트 서비스"):
    return submission_service.create_submission(
        db,
        requester=requester,
        url="https://example.com",
        title=title,
        description="첫인상 피드백 부탁드립니다.",
    )


def test_비로그인_요청_등록_폼은_로그인으로_리다이렉트(client):
    res = client.get("/submissions/new", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/auth/github/login"


def test_요청_등록_폼_제출_성공_흐름(client, login, make_user, db):
    user = make_user(balance=3)
    login(user)
    new_page = client.get("/submissions/new")
    assert "보유 날개" in new_page.text
    assert 'aria-label="날개 잔액 3개"' in new_page.text
    assert '<summary class="account-trigger" aria-label="계정 메뉴">' in new_page.text
    assert "GitHub 계정" not in new_page.text
    assert ">마이<" not in new_page.text
    assert f"@{user.github_username}" in new_page.text
    assert f'href="https://github.com/{user.github_username}"' in new_page.text
    assert 'target="_blank" rel="noopener noreferrer" hx-boost="false"' in new_page.text
    assert f'src="/users/{user.id}/avatar?v=0"' in new_page.text
    assert '<a class="account-action" href="/me"' in new_page.text
    assert '<a class="account-action" href="/me/profile"' in new_page.text
    assert 'class="account-quality account-quality--provisional"' in new_page.text
    assert "평가 수집 중" in new_page.text
    assert ">프로필 설정<" in new_page.text
    assert 'class="account-logout" method="post" action="/auth/logout"' in new_page.text
    assert 'aria-label="피드백 요청하기, 날개 3개 사용"' in new_page.text
    assert 'class="wing-mark"' in new_page.text
    assert '<span class="wing-mark" aria-hidden="true"><i></i></span>' in new_page.text
    assert "WINGS" not in new_page.text
    assert "VIBES" not in new_page.text
    assert "링크와 짧은 맥락을 남기면, 서비스를 직접 써본" not in new_page.text
    csrf_token = _csrf_token(new_page.text)

    res = client.post(
        "/submissions",
        data={
            "url": "https://example.com",
            "title": "내 서비스",
            "description": "봐주세요",
            "csrf_token": csrf_token,
        },
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"].endswith("/result")
    db.refresh(user)
    assert user.vibes_balance == 0


def test_실제_세션_계정_메뉴는_평판_유무에_맞는_상태를_보인다(
    client, make_user, db
):
    new_user = make_user(balance=0)
    client.cookies.set(
        "vibecheck_session",
        _signed_session_cookie(new_user.id),
    )

    provisional_page = client.get("/")

    assert provisional_page.status_code == 200
    assert (
        'class="account-quality account-quality--provisional"'
        in provisional_page.text
    )
    assert "평가 수집 중" in provisional_page.text
    assert "3.5<small>/5" not in provisional_page.text

    established_user = make_user(balance=0)
    db.add(
        ReputationProfile(
            user_id=established_user.id,
            state=ReputationState.healthy,
            quality_score=4.25,
            rating_count=5,
            distinct_rater_count=5,
        )
    )
    db.commit()
    client.cookies.clear()
    client.cookies.set(
        "vibecheck_session",
        _signed_session_cookie(established_user.id),
    )

    healthy_page = client.get("/")

    assert healthy_page.status_code == 200
    assert 'class="account-quality account-quality--healthy"' in healthy_page.text
    assert "좋은 신호" in healthy_page.text
    assert "4.2<small>/5</small>" in healthy_page.text


def test_잔액_부족_시_등록_폼에_에러_표시(client, login, make_user):
    user = make_user(balance=0)
    login(user)
    csrf_token = _csrf_token(client.get("/submissions/new").text)

    res = client.post(
        "/submissions",
        data={
            "url": "https://example.com",
            "title": "내 서비스",
            "description": "봐주세요",
            "csrf_token": csrf_token,
        },
    )

    assert res.status_code == 200
    assert "날개가 부족합니다" in res.text


def test_남의_결과_페이지는_403(client, login, make_user, db):
    requester = make_user(balance=3)
    submission = _create_submission(db, requester)
    stranger = make_user(balance=3)
    login(stranger)

    res = client.get(f"/submissions/{submission.id}/result")

    assert res.status_code == 403
    assert "접근 권한이 없어요" in res.text


def test_결과_페이지_인사이트_렌더링(client, login, make_user, db):
    requester = make_user(balance=3)
    submission = _create_submission(db, requester)
    for score, price in [(4, "월 3,000원까지는 낼 수 있어요"), (5, None)]:
        responder = make_user(balance=0)
        attempt = _ready_attempt(db, submission, responder)
        submission_service.submit_response(
            db,
            submission_id=submission.id,
            responder=responder,
            answer_1=VALID_ANSWER_1,
            score=score,
            reason_text=VALID_REASON,
            price_opinion=price,
            review_attempt_id=attempt.id,
        )
    login(requester)

    res = client.get(f"/submissions/{submission.id}/result")

    assert res.status_code == 200
    assert "평균 흥미 점수" in res.text
    assert "4.5" in res.text
    assert "지불 의향" in res.text
    assert "월 3,000원까지는 낼 수 있어요" in res.text
    assert "사이트 방문하기" in res.text
    assert f'>{submission.url}<' not in res.text
    assert "service-preview__fallback" in res.text


def test_응답_폼_30자_미만_거부와_성공_흐름(client, login, make_user, db):
    requester = make_user(balance=3)
    submission = _create_submission(db, requester)
    responder = make_user(balance=0)
    login(responder)
    form_page = client.get(f"/submissions/{submission.id}/respond")
    assert 'aria-label="응답 보내기, 보상 날개 1개"' in form_page.text
    assert 'class="wing-mark"' in form_page.text
    assert "WING" not in form_page.text
    assert "사이트 방문하기" in form_page.text
    assert "service-preview-button" in form_page.text
    assert "service-preview__fallback" in form_page.text
    assert submission.url not in form_page.text
    assert "서비스를 최소 45초" not in form_page.text
    assert "정답을 찾는 설문" not in form_page.text
    csrf_token = _csrf_token(form_page.text)
    attempt_id = _attempt_id(form_page.text)
    respond_parser = _VisitFlowParser()
    respond_parser.feed(form_page.text)
    assert respond_parser.visit_form is not None
    assert respond_parser.visit_form["method"] == "post"
    assert respond_parser.visit_form["target"] == "_blank"
    assert respond_parser.visit_form["rel"] == "noopener"
    assert respond_parser.visit_form["hx-boost"] == "false"

    visit = client.post(
        f"/submissions/{submission.id}/visit",
        data={"csrf_token": csrf_token, "attempt_id": attempt_id},
        follow_redirects=False,
    )
    assert visit.status_code == 200
    assert visit.request.url.path == f"/submissions/{submission.id}/visit"
    assert "location" not in visit.headers
    assert "form-action 'self'" in visit.headers["content-security-policy"]
    assert visit.headers["referrer-policy"] == "no-referrer"
    assert "먼저 써보고" not in visit.text
    assert "45초" not in visit.text
    assert f'http-equiv="refresh" content="0; url={submission.url}"' in visit.text

    visit_parser = _VisitFlowParser()
    visit_parser.feed(visit.text)
    assert visit_parser.visit_link is not None
    assert visit_parser.visit_link["href"] == submission.url
    assert set((visit_parser.visit_link["rel"] or "").split()) == {
        "noopener",
        "noreferrer",
    }
    assert visit_parser.form_actions == []

    attempt = db.get(ReviewAttempt, UUID(attempt_id))
    assert attempt is not None
    assert attempt.target_opened_at is not None
    attempt.target_opened_at = datetime.now(UTC) - timedelta(seconds=60)
    db.commit()

    short = client.post(
        f"/submissions/{submission.id}/respond",
        data={
            "answer_1": "짧아요",
            "score": 4,
            "reason": "좋아요",
            "csrf_token": csrf_token,
            "attempt_id": attempt_id,
        },
    )
    assert short.status_code == 200
    assert "30자 이상" in short.text

    ok = client.post(
        f"/submissions/{submission.id}/respond",
        data={
            "answer_1": VALID_ANSWER_1,
            "score": 4,
            "reason": VALID_REASON,
            "csrf_token": csrf_token,
            "attempt_id": attempt_id,
        },
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert ok.headers["location"] == "/"
    assert (
        db.scalar(select(Response).where(Response.responder_id == responder.id))
        is not None
    )
    db.refresh(responder)
    assert responder.vibes_balance == 1


def test_게시판_응답_가능만_필터는_본인_요청_제외(client, login, make_user, db):
    me = make_user(balance=3)
    other = make_user(balance=3)
    _create_submission(db, me, title="내가 올린 요청")
    _create_submission(db, other, title="남이 올린 요청")
    login(me)

    res = client.get("/?filter=available")

    assert res.status_code == 200
    assert "남이 올린 요청" in res.text
    assert "내가 올린 요청" not in res.text
    assert "사이트 방문하기" in res.text
    assert ">https://example.com<" not in res.text


def test_404는_HTML_에러_페이지(client):
    res = client.get("/nonexistent")
    assert res.status_code == 404
    assert "페이지를 찾을 수 없어요" in res.text


def test_요청자_취소_라우트는_미사용_날개를_돌려준다(
    client, login, make_user, db
):
    requester = make_user(balance=3)
    submission = _create_submission(db, requester)
    login(requester)
    csrf_token = _csrf_token(
        client.get(f"/submissions/{submission.id}/result").text
    )

    res = client.post(
        f"/submissions/{submission.id}/cancel",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == f"/submissions/{submission.id}/result"
    db.refresh(submission)
    db.refresh(requester)
    assert submission.status == SubmissionStatus.cancelled
    assert requester.vibes_balance == 3


def test_다른_사용자는_요청을_취소할_수_없음(client, login, make_user, db):
    requester = make_user(balance=3)
    submission = _create_submission(db, requester)
    stranger = make_user(balance=3)
    login(stranger)
    csrf_token = _csrf_token(client.get("/").text)

    res = client.post(
        f"/submissions/{submission.id}/cancel",
        data={"csrf_token": csrf_token},
    )

    assert res.status_code == 403
    db.refresh(submission)
    db.refresh(requester)
    assert submission.status == SubmissionStatus.pending
    assert requester.vibes_balance == 0
