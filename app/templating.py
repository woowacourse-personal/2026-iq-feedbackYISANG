from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

# style.css 수정시각을 버전으로 써서 브라우저 캐시를 자동 무효화한다.
_STYLE_PATH = Path(__file__).parent / "static" / "style.css"


def _static_version() -> int:
    try:
        return int(_STYLE_PATH.stat().st_mtime)
    except OSError:
        return 0


def _flash_context(request: Request) -> dict:
    """세션의 플래시 메시지를 꺼내(1회성) 모든 템플릿에 주입한다."""
    context = {"static_version": _static_version()}
    try:
        context["flash"] = request.session.pop("flash", None)
    except AssertionError:
        # SessionMiddleware가 없는 환경(일부 테스트 등)에서는 플래시 없이 렌더링
        context["flash"] = None
    return context


templates = Jinja2Templates(
    directory="app/templates", context_processors=[_flash_context]
)
