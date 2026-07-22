import logging
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.flash import flash
from app.models import User
from app.services.profile_images import normalize_github_avatar_url
from app.services import vibes

router = APIRouter(prefix="/auth", tags=["auth"])

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_API = "https://api.github.com/user"
logger = logging.getLogger(__name__)


@router.get("/github/login")
def github_login(request: Request):
    if not settings.github_client_id:
        raise HTTPException(
            status_code=500,
            detail="GITHUB_CLIENT_ID가 설정되지 않았습니다. .env 파일을 확인하세요.",
        )
    # CSRF 방지용 state를 세션에 저장하고 callback에서 대조한다.
    state = secrets.token_urlsafe(16)
    request.session["oauth_state"] = state
    params = urlencode(
        {
            "client_id": settings.github_client_id,
            "redirect_uri": settings.github_oauth_redirect_uri,
            # MVP에서 이메일은 사용하지 않으므로 최소 권한만 요청한다.
            "scope": "read:user",
            "state": state,
        }
    )
    authorize_url = f"{GITHUB_AUTHORIZE_URL}?{params}"
    # hx-boost된 링크가 외부(github.com) 리다이렉트를 XHR로 따라가면 CORS로
    # 조용히 실패한다. htmx 요청에는 HX-Redirect로 전체 페이지 이동을 지시한다.
    if request.headers.get("HX-Request") == "true":
        return Response(status_code=200, headers={"HX-Redirect": authorize_url})
    return RedirectResponse(authorize_url)


@router.get("/github/callback")
def github_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    # 사용자가 GitHub 인가 화면에서 거부하면 code 없이 error 파라미터로 돌아온다.
    if error is not None or code is None or state is None:
        request.session.pop("oauth_state", None)
        return RedirectResponse("/")

    saved_state = request.session.pop("oauth_state", None)
    if (
        not isinstance(saved_state, str)
        or not secrets.compare_digest(saved_state, state)
    ):
        raise HTTPException(status_code=400, detail="잘못된 OAuth state입니다.")

    request_id = getattr(request.state, "request_id", "unknown")
    stage = "token"
    try:
        with httpx.Client(timeout=httpx.Timeout(10, connect=5)) as client:
            token_res = client.post(
                GITHUB_TOKEN_URL,
                data={
                    "client_id": settings.github_client_id,
                    "client_secret": settings.github_client_secret,
                    "code": code,
                    "redirect_uri": settings.github_oauth_redirect_uri,
                },
                headers={"Accept": "application/json"},
            )
            token_res.raise_for_status()
            token_payload = token_res.json()
            if not isinstance(token_payload, dict):
                raise ValueError("unexpected token response")
            access_token = token_payload.get("access_token")
            if not isinstance(access_token, str) or not access_token:
                raise ValueError("missing access token")

            stage = "user"
            user_res = client.get(
                GITHUB_USER_API,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            user_res.raise_for_status()
            gh_user = user_res.json()
    except httpx.HTTPStatusError as exc:
        # 응답 본문에는 토큰 관련 정보가 포함될 수 있어 상태 코드만 기록한다.
        logger.warning(
            "GitHub OAuth %s 응답 실패 status=%s request_id=%s",
            stage,
            exc.response.status_code,
            request_id,
        )
        status_code = 400 if stage == "token" else 502
        raise HTTPException(
            status_code=status_code,
            detail="GitHub 인증을 완료하지 못했습니다. 잠시 후 다시 시도해주세요.",
        ) from exc
    except httpx.RequestError as exc:
        logger.warning(
            "GitHub OAuth %s 연결 실패 request_id=%s error=%s",
            stage,
            request_id,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=502,
            detail="GitHub에 연결할 수 없습니다. 잠시 후 다시 시도해주세요.",
        ) from exc
    except (ValueError, TypeError) as exc:
        logger.warning(
            "GitHub OAuth %s 응답 형식 오류 request_id=%s",
            stage,
            request_id,
        )
        raise HTTPException(
            status_code=400 if stage == "token" else 502,
            detail="GitHub 인증 응답을 확인할 수 없습니다. 잠시 후 다시 시도해주세요.",
        ) from exc

    if not isinstance(gh_user, dict):
        raise HTTPException(status_code=502, detail="GitHub 사용자 정보를 확인할 수 없습니다.")
    github_id = gh_user.get("id")
    github_username = gh_user.get("login")
    github_email = gh_user.get("email")
    github_avatar_url = normalize_github_avatar_url(gh_user.get("avatar_url"))
    if not isinstance(github_email, str):
        github_email = None
    if not isinstance(github_id, int) or not isinstance(github_username, str):
        logger.warning("GitHub 사용자 필드 누락 request_id=%s", request_id)
        raise HTTPException(status_code=502, detail="GitHub 사용자 정보를 확인할 수 없습니다.")

    user = db.scalar(select(User).where(User.github_id == github_id))
    is_new_user = user is None
    if user is None:
        user = User(
            github_id=github_id,
            github_username=github_username,
            github_avatar_url=github_avatar_url,
            email=github_email,
        )
        db.add(user)
        db.flush()
        vibes.grant_signup_bonus(db, user)
    else:
        # 유저명이 바뀌었을 수 있으므로 로그인 시 최신화한다.
        user.github_username = github_username
        if (
            github_avatar_url is not None
            and github_avatar_url != user.github_avatar_url
        ):
            user.github_avatar_url = github_avatar_url
            user.avatar_version += 1
    db.commit()

    request.session["user_id"] = user.id
    if is_new_user:
        flash(request, f"가입 완료! 날개 3개를 드렸어요. 환영합니다, {user.github_username}님!")
    else:
        flash(request, f"다시 오셨네요, {user.github_username}님!")
    return RedirectResponse("/")


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    flash(request, "로그아웃 됐습니다.", "info")
    return RedirectResponse("/", status_code=303)
