import logging
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.routers import auth


@pytest.fixture
def client(db):
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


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
