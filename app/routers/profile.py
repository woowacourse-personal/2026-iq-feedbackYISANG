from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response as HTTPResponse

from app.database import get_db
from app.dependencies import require_user
from app.flash import flash
from app.models import ProfileImage, User
from app.services import profile_images
from app.templating import templates

router = APIRouter()

_IMMUTABLE_IMAGE_HEADERS = {
    "Cache-Control": "public, max-age=31536000, immutable",
}
_GITHUB_IMAGE_HEADERS = {
    "Cache-Control": "public, max-age=3600",
    "Referrer-Policy": "no-referrer",
}
_UNCACHED_REDIRECT_HEADERS = {
    "Cache-Control": "no-store",
}


@router.get("/users/{user_id}/avatar", name="user_avatar")
def user_avatar(
    user_id: int,
    v: int | None = Query(None, ge=0),
    db: Session = Depends(get_db),
):
    row = db.execute(
        select(User, ProfileImage)
        .outerjoin(ProfileImage, ProfileImage.user_id == User.id)
        .where(User.id == user_id)
    ).one_or_none()
    if row is None:
        return HTTPResponse(status_code=404)

    user, image = row
    if v != user.avatar_version:
        return RedirectResponse(
            f"/users/{user.id}/avatar?v={user.avatar_version}",
            status_code=307,
            headers=_UNCACHED_REDIRECT_HEADERS,
        )
    if image is not None:
        return HTTPResponse(
            content=image.image_data,
            media_type=image.content_type,
            headers=_IMMUTABLE_IMAGE_HEADERS,
        )
    return RedirectResponse(
        profile_images.github_avatar_url(user),
        status_code=307,
        headers=_GITHUB_IMAGE_HEADERS,
    )


def _profile_page(
    request: Request,
    *,
    user: User,
    has_custom_image: bool,
    error: str | None = None,
):
    return templates.TemplateResponse(
        request,
        "profile.html",
        {
            "user": user,
            "has_custom_image": has_custom_image,
            "error": error,
        },
        status_code=400 if error else 200,
    )


@router.get("/me/profile")
def profile_page(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    return _profile_page(
        request,
        user=user,
        has_custom_image=db.get(ProfileImage, user.id) is not None,
    )


@router.post("/me/profile/avatar")
async def update_profile_image(
    request: Request,
    avatar: UploadFile = File(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    declared_content_type = avatar.content_type
    data = await avatar.read(profile_images.MAX_PROFILE_IMAGE_BYTES + 1)
    await avatar.close()
    try:
        normalized_data = await run_in_threadpool(
            profile_images.normalize_image,
            data,
            declared_content_type,
        )
    except profile_images.ProfileImageError as exc:
        db.rollback()
        return _profile_page(
            request,
            user=user,
            has_custom_image=db.get(ProfileImage, user.id) is not None,
            error=str(exc),
        )

    # CPU가 큰 이미지 변환을 끝낸 뒤에만 사용자 행을 잠가, 동시 업로드와
    # 초기화의 version 증가를 짧은 트랜잭션으로 직렬화한다.
    locked_user = db.scalar(
        select(User).where(User.id == user.id).with_for_update()
    )
    if locked_user is None:
        return RedirectResponse("/auth/github/login", status_code=303)
    profile_images.save_normalized_profile_image(
        db,
        user=locked_user,
        normalized_data=normalized_data,
    )

    db.commit()
    flash(request, "프로필 사진을 바꿨습니다.")
    return RedirectResponse("/me/profile", status_code=303)


@router.post("/me/profile/avatar/reset")
def reset_profile_image(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    locked_user = db.scalar(
        select(User).where(User.id == user.id).with_for_update()
    )
    if locked_user is None:
        return RedirectResponse("/auth/github/login", status_code=303)
    changed = profile_images.reset_profile_image(db, user=locked_user)
    db.commit()
    if changed:
        flash(request, "GitHub 프로필 사진으로 돌아왔습니다.", "info")
    else:
        flash(request, "이미 GitHub 프로필 사진을 사용하고 있습니다.", "info")
    return RedirectResponse("/me/profile", status_code=303)
