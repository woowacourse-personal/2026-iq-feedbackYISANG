from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User


def get_current_user(
    request: Request, db: Session = Depends(get_db)
) -> User | None:
    """세션 쿠키의 user_id로 현재 로그인 유저를 조회한다. 비로그인 시 None."""
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    user = db.get(User, user_id)
    if user is None:
        # 세션은 있는데 유저가 없으면(삭제 등) 세션을 정리한다.
        request.session.clear()
    return user


def require_user(user: User | None = Depends(get_current_user)) -> User:
    """로그인이 필요한 페이지용. 비로그인 시 GitHub 로그인으로 보낸다."""
    if user is None:
        raise HTTPException(
            status_code=303, headers={"Location": "/auth/github/login"}
        )
    return user
