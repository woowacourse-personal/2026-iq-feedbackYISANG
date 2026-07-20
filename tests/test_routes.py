import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.dependencies import get_current_user
from app.main import app
from app.models import Response, User
from app.services import submissions as submission_service

VALID_ANSWER_1 = "메모와 회고를 이어주는 기록 서비스로 이해했습니다."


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

    res = client.post(
        "/submissions",
        data={
            "url": "https://example.com",
            "title": "내 서비스",
            "description": "봐주세요",
        },
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"].endswith("/result")
    db.refresh(user)
    assert user.vibes_balance == 0


def test_잔액_부족_시_등록_폼에_에러_표시(client, login, make_user):
    user = make_user(balance=0)
    login(user)

    res = client.post(
        "/submissions",
        data={
            "url": "https://example.com",
            "title": "내 서비스",
            "description": "봐주세요",
        },
    )

    assert res.status_code == 200
    assert "Vibes 잔액이 부족합니다" in res.text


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
        submission_service.submit_response(
            db,
            submission_id=submission.id,
            responder=responder,
            answer_1=VALID_ANSWER_1,
            score=score,
            reason_text="흥미로웠습니다.",
            price_opinion=price,
        )
    login(requester)

    res = client.get(f"/submissions/{submission.id}/result")

    assert res.status_code == 200
    assert "평균 흥미 점수" in res.text
    assert "4.5" in res.text
    assert "지불 의향 모아보기" in res.text
    assert "월 3,000원까지는 낼 수 있어요" in res.text


def test_응답_폼_15자_미만_거부와_성공_흐름(client, login, make_user, db):
    requester = make_user(balance=3)
    submission = _create_submission(db, requester)
    responder = make_user(balance=0)
    login(responder)

    short = client.post(
        f"/submissions/{submission.id}/respond",
        data={"answer_1": "짧아요", "score": 4, "reason": "좋아요"},
    )
    assert short.status_code == 200
    assert "15자 이상" in short.text

    ok = client.post(
        f"/submissions/{submission.id}/respond",
        data={"answer_1": VALID_ANSWER_1, "score": 4, "reason": "좋아요"},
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


def test_404는_HTML_에러_페이지(client):
    res = client.get("/nonexistent")
    assert res.status_code == 404
    assert "페이지를 찾을 수 없어요" in res.text
