import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from collections.abc import Mapping

from fastapi import Request, Response
from fastapi.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings

access_logger = logging.getLogger("vibecheck.access")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class _RequestBodyTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    """Content-Length 유무와 무관하게 수신 본문 크기를 제한한다."""

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        max_bytes_by_path: Mapping[str, int] | None = None,
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.max_bytes_by_path = dict(max_bytes_by_path or {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = self.max_bytes_by_path.get(scope.get("path", ""), self.max_bytes)
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length", b"")
        if content_length.isdigit() and int(content_length) > max_bytes:
            await PlainTextResponse("요청 본문이 너무 큽니다.", status_code=413)(
                scope, receive, send
            )
            return

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise _RequestBodyTooLarge
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _RequestBodyTooLarge:
            if response_started:
                raise
            await PlainTextResponse("요청 본문이 너무 큽니다.", status_code=413)(
                scope, receive, send
            )


def _request_id(request: Request) -> str:
    candidate = request.headers.get("X-Request-ID", "")
    if _SAFE_REQUEST_ID.fullmatch(candidate):
        return candidate
    return uuid.uuid4().hex


def request_id_for(request: Request) -> str:
    """이미 배정한 요청 ID를 재사용하고, 없을 때만 안전하게 새로 만든다."""
    existing = getattr(request.state, "request_id", "")
    if isinstance(existing, str) and _SAFE_REQUEST_ID.fullmatch(existing):
        return existing
    request_id = _request_id(request)
    request.state.request_id = request_id
    return request_id


def apply_security_headers(response: Response, *, request_id: str) -> Response:
    """정상 응답과 ServerErrorMiddleware의 500 응답에 같은 헤더를 적용한다."""
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self' https://unpkg.com; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self' data:; "
        "img-src 'self' https://avatars.githubusercontent.com; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    )
    if settings.is_deployed:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


async def secure_access_log(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """보안 헤더를 적용하고 쿼리스트링/쿠키 없는 접근 로그를 남긴다."""
    started_at = time.perf_counter()
    request_id = request_id_for(request)
    status_code = 500
    response: Response | None = None

    try:
        response = await call_next(request)
        status_code = response.status_code
    finally:
        # OAuth code/state, 쿠키, 폼 본문이 섞이지 않도록 path만 기록한다.
        access_logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": status_code,
                    "git_sha": settings.deployment_sha,
                    "duration_ms": round(
                        (time.perf_counter() - started_at) * 1000, 2
                    ),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

    # call_next가 응답 없이 끝나면 예외가 이미 전파됐으므로 이 지점에 오지 않는다.
    assert response is not None
    return apply_security_headers(response, request_id=request_id)
