from io import BytesIO
from urllib.parse import urlsplit, urlunsplit
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.orm import Session

from app.models import ProfileImage, User

MAX_PROFILE_IMAGE_BYTES = 2 * 1024 * 1024
# multipart 경계와 CSRF 필드를 포함한 요청 전체에는 작은 여유를 둔다.
MAX_PROFILE_IMAGE_REQUEST_BYTES = MAX_PROFILE_IMAGE_BYTES + 64 * 1024
MAX_PROFILE_IMAGE_PIXELS = 16_000_000
MAX_NORMALIZED_IMAGE_BYTES = 128 * 1024
PROFILE_IMAGE_SIZE = (256, 256)

_CONTENT_TYPE_ALIASES = {
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/png": "image/png",
    "image/webp": "image/webp",
}


class ProfileImageError(ValueError):
    pass


_PIL_FORMATS = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}


def normalize_github_avatar_url(value: object) -> str | None:
    """OAuth 응답의 아바타 URL을 GitHub 공식 이미지 호스트로만 제한한다."""
    if not isinstance(value, str):
        return None
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.hostname != "avatars.githubusercontent.com"
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or not parsed.path.startswith("/u/")
    ):
        return None
    netloc = "avatars.githubusercontent.com" if port is None else parsed.netloc
    return urlunsplit(("https", netloc, parsed.path, parsed.query, ""))


def github_avatar_url(user: User) -> str:
    stored = normalize_github_avatar_url(user.github_avatar_url)
    if stored is not None:
        return stored
    return f"https://avatars.githubusercontent.com/u/{user.github_id}?v=4&s=160"


def normalize_image(data: bytes, declared_content_type: str | None) -> bytes:
    if not data:
        raise ProfileImageError("프로필 사진 파일을 선택해주세요.")
    if len(data) > MAX_PROFILE_IMAGE_BYTES:
        raise ProfileImageError("프로필 사진은 2MB 이하로 올려주세요.")

    normalized_type = _CONTENT_TYPE_ALIASES.get(
        (declared_content_type or "").lower()
    )
    if normalized_type is None:
        raise ProfileImageError("PNG, JPEG, WebP 이미지만 올릴 수 있습니다.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                detected_format = image.format
                width, height = image.size
                frame_count = getattr(image, "n_frames", 1)
                if detected_format != _PIL_FORMATS[normalized_type]:
                    raise ProfileImageError(
                        "파일 형식과 이미지 내용이 일치하지 않습니다."
                    )
                if width * height > MAX_PROFILE_IMAGE_PIXELS:
                    raise ProfileImageError(
                        "이미지 해상도는 1,600만 픽셀 이하만 가능합니다."
                    )
                if frame_count != 1:
                    raise ProfileImageError(
                        "움직이는 이미지는 프로필 사진으로 사용할 수 없습니다."
                    )
                image.verify()

        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as source:
                source.seek(0)
                oriented = ImageOps.exif_transpose(source)
                fitted = ImageOps.fit(
                    oriented,
                    PROFILE_IMAGE_SIZE,
                    method=Image.Resampling.LANCZOS,
                )
                mode = "RGBA" if "A" in fitted.getbands() else "RGB"
                normalized = fitted.convert(mode)

                for quality in (82, 74, 66):
                    output = BytesIO()
                    normalized.save(
                        output,
                        format="WEBP",
                        quality=quality,
                        method=6,
                        exact=True,
                    )
                    result = output.getvalue()
                    if len(result) <= MAX_NORMALIZED_IMAGE_BYTES:
                        return result
    except ProfileImageError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ProfileImageError("이미지 해상도가 너무 큽니다.") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise ProfileImageError("손상되었거나 지원하지 않는 이미지입니다.") from None

    raise ProfileImageError("이미지를 안전한 크기로 변환할 수 없습니다.")


def save_normalized_profile_image(
    db: Session,
    *,
    user: User,
    normalized_data: bytes,
) -> ProfileImage:
    if not normalized_data or len(normalized_data) > MAX_NORMALIZED_IMAGE_BYTES:
        raise ProfileImageError("이미지를 안전한 크기로 저장할 수 없습니다.")
    image = db.get(ProfileImage, user.id)
    if image is None:
        image = ProfileImage(
            user_id=user.id,
            content_type="image/webp",
            image_data=normalized_data,
        )
        db.add(image)
    else:
        image.content_type = "image/webp"
        image.image_data = normalized_data
    user.avatar_version += 1
    db.flush()
    return image


def reset_profile_image(db: Session, *, user: User) -> bool:
    image = db.get(ProfileImage, user.id)
    if image is None:
        return False
    db.delete(image)
    user.avatar_version += 1
    db.flush()
    return True
