from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.security import get_csrf_token

# 정적 자산 수정시각을 버전으로 써서 브라우저 캐시를 자동 무효화한다.
_STATIC_PATHS = (
    Path(__file__).parent / "static" / "style.css",
    Path(__file__).parent / "static" / "app.js",
    Path(__file__).parent / "static" / "favicon-yisang.png",
    Path(__file__).parent / "static" / "logo-yisang.png",
    Path(__file__).parent / "static" / "og-feedback-yisang.png",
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
