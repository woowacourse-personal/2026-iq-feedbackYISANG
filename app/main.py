import logging

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.routers import auth, pages, submissions

if settings.session_secret in ("dev-secret-change-me", "change-me"):
    logging.getLogger(__name__).warning(
        "SESSION_SECRET이 기본값입니다. 이 키를 아는 사람은 세션 쿠키를 위조해 "
        "임의 유저로 로그인할 수 있으므로 배포 전 반드시 변경하세요."
    )

app = FastAPI(title="VibeCheck")
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(auth.router)
app.include_router(pages.router)
app.include_router(submissions.router)
