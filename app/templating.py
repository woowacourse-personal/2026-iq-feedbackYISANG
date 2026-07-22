from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.security import get_csrf_token

# 정적 자산 수정시각을 버전으로 써서 브라우저 캐시를 자동 무효화한다.
_STATIC_PATHS = (
    Path(__file__).parent / "static" / "style.css",
    Path(__file__).parent / "static" / "app.js",
    Path(__file__).parent / "static" / "favicon-yisang.png",
    Path(__file__).parent / "static" / "logo-yisang.png",
    Path(__file__).parent / "static" / "og-feedback-yisang-v2.png",
    Path(__file__).parent / "static" / "hero-feedback-yisang.webp",
)


def _static_version() -> int:
    try:
        return int(max(path.stat().st_mtime for path in _STATIC_PATHS))
    except OSError:
        return 0


def _common_context(request: Request) -> dict:
    """모든 템플릿에 공통 보안 토큰과 플래시 메시지를 주입한다."""
    context = {
        "static_version": _static_version(),
        "csrf_token": get_csrf_token(request),
        "account_reputation": getattr(
            request.state, "account_reputation", None
        ),
    }
    try:
        context["flash"] = request.session.pop("flash", None)
    except AssertionError:
        # SessionMiddleware가 없는 환경(일부 테스트 등)에서는 플래시 없이 렌더링
        context["flash"] = None
    return context


templates = Jinja2Templates(
    directory="app/templates", context_processors=[_common_context]
)


def _avatar_url(user: object) -> str:
    user_id = int(getattr(user, "id"))
    version = int(getattr(user, "avatar_version", 0))
    return f"/users/{user_id}/avatar?v={version}"


def _github_profile_url(user: object) -> str:
    username = quote(str(getattr(user, "github_username")), safe="")
    return f"https://github.com/{username}"


def _submission_preview_url(submission: object) -> str | None:
    preview = getattr(submission, "preview", None)
    if preview is None or getattr(preview, "status", None) != "ready":
        return None
    version = int(getattr(preview, "version", 0))
    if version <= 0:
        return None
    submission_id = int(getattr(submission, "id"))
    return f"/submissions/{submission_id}/preview?v={version}"


def _site_preview_capture_enabled() -> bool:
    return settings.site_preview_capture_enabled


templates.env.globals["avatar_url"] = _avatar_url
templates.env.globals["github_profile_url"] = _github_profile_url
templates.env.globals["submission_preview_url"] = _submission_preview_url
templates.env.globals["site_preview_capture_enabled"] = (
    _site_preview_capture_enabled
)
