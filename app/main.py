import logging

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.database import SessionLocal
from app.models import User
from app.routers import auth, pages, submissions
from app.templating import templates

if settings.session_secret in ("dev-secret-change-me", "change-me"):
    if settings.is_production:
        # 공개된 기본 키로는 세션 쿠키를 누구나 위조할 수 있으므로 기동을 거부한다.
        raise RuntimeError(
            "프로덕션에서는 SESSION_SECRET을 반드시 설정해야 합니다. "
            "`openssl rand -hex 32` 결과를 환경변수로 넣어주세요."
        )
    logging.getLogger(__name__).warning(
        "SESSION_SECRET이 기본값입니다. 이 키를 아는 사람은 세션 쿠키를 위조해 "
        "임의 유저로 로그인할 수 있으므로 배포 전 반드시 변경하세요."
    )

app = FastAPI(title="VibeCheck")
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    # 프로덕션(HTTPS)에서는 세션 쿠키를 Secure로 제한한다
    https_only=settings.is_production,
)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(auth.router)
app.include_router(pages.router)
app.include_router(submissions.router)

ERROR_PAGES = {
    400: ("🧾", "요청 형식이 올바르지 않아요"),
    403: ("🔒", "접근 권한이 없어요"),
    404: ("🧭", "페이지를 찾을 수 없어요"),
    500: ("⚠️", "서버에 문제가 발생했어요"),
}


def _current_user_safe(request: Request) -> User | None:
    """예외 핸들러에서는 의존성을 못 쓰므로 세션에서 직접 유저를 읽는다."""
    try:
        user_id = request.session.get("user_id")
    except (AssertionError, KeyError):
        return None
    if user_id is None:
        return None
    with SessionLocal() as db:
        return db.get(User, user_id)


def _render_error(request: Request, status_code: int, detail: str | None):
    emoji, headline = ERROR_PAGES.get(status_code, ERROR_PAGES[500])
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "user": _current_user_safe(request),
            "status_code": status_code,
            "emoji": emoji,
            "headline": headline,
            "detail": detail,
        },
        status_code=status_code,
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_as_html(request: Request, exc: StarletteHTTPException):
    # require_user 등의 리다이렉트용 예외는 그대로 통과시킨다.
    if exc.status_code in (301, 302, 303, 307, 308):
        return Response(status_code=exc.status_code, headers=exc.headers)
    detail = exc.detail if isinstance(exc.detail, str) else None
    return _render_error(request, exc.status_code, detail)


@app.exception_handler(RequestValidationError)
async def validation_exception_as_html(request: Request, exc: RequestValidationError):
    return _render_error(request, 400, None)


@app.exception_handler(Exception)
async def server_error_as_html(request: Request, exc: Exception):
    logging.getLogger(__name__).exception("처리되지 않은 서버 오류", exc_info=exc)
    return _render_error(request, 500, "잠시 후 다시 시도해주세요.")
