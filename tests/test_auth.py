import logging
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import settings
from app.main import app
from app.models import User
from app.routers import auth


@pytest.fixture
def client(db):
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_GitHub_로그인은_배포환경에_설정된_콜백_URL을_그대로_사용한다(
    client, monkeypatch
):
    callback_url = (
        "https://vibecheck-production-da09.up.railway.app/auth/github/callback"
    )
    monkeypatch.setattr(settings, "github_client_id", "test-client")
    monkeypatch.setattr(settings, "github_oauth_redirect_uri", callback_url)

    response = client.get("/auth/github/login", follow_redirects=False)
    query = parse_qs(urlsplit(response.headers["location"]).query)

    assert response.status_code == 307
    assert query["client_id"] == ["test-client"]
    assert query["redirect_uri"] == [callback_url]
    assert query["scope"] == ["read:user"]


def test_GitHub_토큰_교환_실패는_민감정보_없이_처리한다(
    client, monkeypatch, caplog
):
    monkeypatch.setattr(settings, "github_client_id", "test-client")
    monkeypatch.setattr(settings, "github_client_secret", "test-secret")

    real_client = httpx.Client

    def failing_client(*args, **kwargs):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(401, json={"error": "bad_code"})
        )
        return real_client(transport=transport)

    monkeypatch.setattr(auth.httpx, "Client", failing_client)
    login_response = client.get("/auth/github/login", follow_redirects=False)
    state = parse_qs(urlsplit(login_response.headers["location"]).query)["state"][0]

    with caplog.at_level(logging.INFO):
        response = client.get(
            "/auth/github/callback",
            params={"code": "oauth-code-must-not-leak", "state": state},
        )

    assert response.status_code == 400
    assert "GitHub 인증을 완료하지 못했습니다" in response.text
    # TestClient 자체의 httpx 디버그 로그는 호출 URL 전체를 기록한다. 운영
    # 애플리케이션 로그만 대상으로 OAuth code/secret 비노출을 검증한다.
    logs = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith(("app.", "vibecheck."))
    )
    assert "oauth-code-must-not-leak" not in logs
    assert "test-secret" not in logs


def test_GitHub_OAuth_state가_다르면_외부_요청_전에_거부한다(
    client, monkeypatch
):
    monkeypatch.setattr(settings, "github_client_id", "test-client")
    client.get("/auth/github/login", follow_redirects=False)

    def must_not_call(*args, **kwargs):
        raise AssertionError("잘못된 state에서는 GitHub를 호출하면 안 됩니다")

    monkeypatch.setattr(auth.httpx, "Client", must_not_call)
    response = client.get(
        "/auth/github/callback",
        params={"code": "some-code", "state": "tampered-state"},
    )

    assert response.status_code == 400
    assert "잘못된 OAuth state" in response.text


def test_GitHub_OAuth_프로필_사진_URL을_안전하게_저장한다(
    client, monkeypatch, db
):
    monkeypatch.setattr(settings, "github_client_id", "test-client")
    monkeypatch.setattr(settings, "github_client_secret", "test-secret")
    real_client = httpx.Client

    def github_handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL(auth.GITHUB_TOKEN_URL):
            return httpx.Response(200, json={"access_token": "safe-token"})
        if request.url == httpx.URL(auth.GITHUB_USER_API):
            return httpx.Response(
                200,
                json={
                    "id": 4242,
                    "login": "yisang-maker",
                    "email": None,
                    "avatar_url": "https://avatars.githubusercontent.com/u/4242?v=4",
                },
            )
        raise AssertionError(f"예상하지 못한 GitHub 요청: {request.url}")

    def github_client(*args, **kwargs):
        return real_client(transport=httpx.MockTransport(github_handler))

    monkeypatch.setattr(auth.httpx, "Client", github_client)
    login_response = client.get("/auth/github/login", follow_redirects=False)
    state = parse_qs(urlsplit(login_response.headers["location"]).query)["state"][0]

    callback = client.get(
        "/auth/github/callback",
        params={"code": "valid-code", "state": state},
        follow_redirects=False,
    )

    assert callback.status_code == 307
    db.expire_all()
    user = db.scalar(select(User).where(User.github_id == 4242))
    assert user is not None
    assert user.github_avatar_url == "https://avatars.githubusercontent.com/u/4242?v=4"
