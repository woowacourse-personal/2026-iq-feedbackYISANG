from fastapi import Depends, Request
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
