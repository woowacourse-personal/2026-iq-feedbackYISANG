import secrets

from fastapi import HTTPException, Request

CSRF_SESSION_KEY = "_csrf_token"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_csrf_token(request: Request) -> str:
    """세션별 CSRF 토큰을 만들고 템플릿에서 재사용한다."""
    token = request.session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or len(token) < 32:
        token = secrets.token_urlsafe(32)
        request.session[CSRF_SESSION_KEY] = token
    return token


async def require_csrf(request: Request) -> None:
    """상태를 변경하는 모든 인바운드 요청의 CSRF 토큰을 검증한다.

    HTML 폼은 ``csrf_token`` 필드를, JSON/프로그램 클라이언트는
    ``X-CSRF-Token`` 헤더를 사용한다. OAuth callback은 GET이고 별도의
    state 검증을 수행하므로 이 검사 대상이 아니다.
    """
    if request.method not in UNSAFE_METHODS:
        return

    expected = request.session.get(CSRF_SESSION_KEY)
    supplied = request.headers.get("X-CSRF-Token")
    if supplied is None:
        content_type = request.headers.get("content-type", "")
        if content_type.startswith(
            ("application/x-www-form-urlencoded", "multipart/form-data")
        ):
            form = await request.form()
            value = form.get("csrf_token")
            supplied = value if isinstance(value, str) else None

    if (
        not isinstance(expected, str)
        or not isinstance(supplied, str)
        or not secrets.compare_digest(expected, supplied)
    ):
        raise HTTPException(
            status_code=403,
            detail="보안 토큰이 만료되었어요. 페이지를 새로고침한 뒤 다시 시도해주세요.",
        )
