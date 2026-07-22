import logging
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request

from app.database import get_db
from app.main import _current_user_safe, app


@pytest.fixture
def client(db):
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _csrf_token(html: str) -> str:
    match = re.search(r'<meta name="csrf-token" content="([^"]+)">', html)
    assert match is not None
    return match.group(1)


def test_헬스체크와_DB_준비상태(client):
    health = client.get("/healthz")
    ready = client.get("/readyz")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}


def test_DB_연결_실패시_readyz는_503(client):
    class BrokenSession:
        def execute(self, statement):
            raise SQLAlchemyError("database unavailable")

    def broken_db():
        yield BrokenSession()

    app.dependency_overrides[get_db] = broken_db
    try:
        response = client.get("/readyz")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_보안헤더와_요청_ID가_응답에_포함된다(client):
    response = client.get("/healthz", headers={"X-Request-ID": "test-request-1"})

    assert response.headers["x-request-id"] == "test-request-1"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert (
        "img-src 'self' https://avatars.githubusercontent.com"
        in response.headers["content-security-policy"]
    )
    assert "img-src 'self' data:" not in response.headers["content-security-policy"]


def test_허용하지_않은_Host는_거부한다():
    with TestClient(app, base_url="http://evil.example") as bad_host_client:
        response = bad_host_client.get("/healthz")
    assert response.status_code == 400


def test_access_log는_쿼리스트링을_기록하지_않는다(client, caplog):
    with caplog.at_level(logging.INFO, logger="vibecheck.access"):
        response = client.get("/healthz?code=do-not-log-this")

    assert response.status_code == 200
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert '"path":"/healthz"' in messages
    assert "do-not-log-this" not in messages


def test_CSRF_토큰_없는_POST는_거부하고_정상_토큰은_통과한다(client):
    rejected = client.post("/auth/logout", follow_redirects=False)
    assert rejected.status_code == 403

    token = _csrf_token(client.get("/").text)
    accepted = client.post(
        "/auth/logout",
        data={"csrf_token": token},
        follow_redirects=False,
    )
    assert accepted.status_code == 303
    assert accepted.headers["location"] == "/"


def test_로그아웃은_GET으로_상태를_변경하지_않는다(client):
    response = client.get("/auth/logout")
    assert response.status_code == 405


def test_64KiB를_넘는_요청_본문은_거부한다(client):
    response = client.post(
        "/auth/logout",
        content=b"x" * (64 * 1024 + 1),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 413


def test_처리되지_않은_500에도_요청_ID와_보안_헤더가_붙는다():
    def broken_db():
        raise RuntimeError("unexpected database failure")

    app.dependency_overrides[get_db] = broken_db
    try:
        with TestClient(app, raise_server_exceptions=False) as failing_client:
            response = failing_client.get(
                "/", headers={"X-Request-ID": "error-request-1"}
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 500
    assert response.headers["x-request-id"] == "error-request-1"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


def test_오류_페이지_유저_조회는_DB_장애를_전파하지_않는다(monkeypatch):
    class BrokenSession:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def get(self, model, user_id):
            raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr("app.main.SessionLocal", lambda: BrokenSession())
    request = Request({"type": "http", "session": {"user_id": 42}})

    assert _current_user_safe(request) is None
