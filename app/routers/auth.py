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
from app.services import vibes

router = APIRouter(prefix="/auth", tags=["auth"])

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_API = "https://api.github.com/user"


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
            "scope": "read:user user:email",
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
    if saved_state is None or saved_state != state:
        raise HTTPException(status_code=400, detail="잘못된 OAuth state입니다.")

    with httpx.Client(timeout=10) as client:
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
        access_token = token_res.json().get("access_token")
        if not access_token:
            raise HTTPException(
                status_code=400, detail="GitHub 토큰 교환에 실패했습니다."
            )
        user_res = client.get(
            GITHUB_USER_API,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        gh_user = user_res.json()

    user = db.scalar(select(User).where(User.github_id == gh_user["id"]))
    is_new_user = user is None
    if user is None:
        user = User(
            github_id=gh_user["id"],
            github_username=gh_user["login"],
            email=gh_user.get("email"),
        )
        db.add(user)
        db.flush()
        vibes.grant_signup_bonus(db, user)
    else:
        # 유저명이 바뀌었을 수 있으므로 로그인 시 최신화한다.
        user.github_username = gh_user["login"]
    db.commit()

    request.session["user_id"] = user.id
    if is_new_user:
        flash(request, f"가입 완료! ⚡3이 지급됐어요. 환영합니다, {user.github_username}님!")
    else:
        flash(request, f"다시 오셨네요, {user.github_username}님!")
    return RedirectResponse("/")


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    flash(request, "로그아웃 됐습니다.", "info")
    return RedirectResponse("/")
