from io import BytesIO
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.database import SessionLocal
from app.dependencies import get_current_user
from app.main import app
from app.models import ProfileImage, User
from app.services.profile_images import normalize_github_avatar_url


def _csrf_token(html: str) -> str:
    match = re.search(r'<meta name="csrf-token" content="([^"]+)">', html)
    assert match is not None
    return match.group(1)


def _image_bytes(
    format_: str = "PNG",
    *,
    size: tuple[int, int] = (96, 72),
) -> bytes:
    image = Image.new("RGB", size, (210, 38, 31))
    output = BytesIO()
    image.save(output, format=format_)
    return output.getvalue()


@pytest.fixture
def client(db):
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def login():
    def _login(user: User) -> None:
        def _override():
            session = SessionLocal()
            try:
                return session.get(User, user.id)
            finally:
                session.close()

        app.dependency_overrides[get_current_user] = _override

    yield _login
    app.dependency_overrides.clear()


def test_GitHub_기본_사진과_프로필_화면을_제공한다(
    client, login, make_user
):
    user = make_user()
    login(user)

    page = client.get("/me/profile")
    avatar = client.get(f"/users/{user.id}/avatar?v=0", follow_redirects=False)

    assert page.status_code == 200
    assert '<div class="page-shell profile-page">' in page.text
    assert "프로필 설정" in page.text
    assert f'src="/users/{user.id}/avatar?v=0"' in page.text
    assert f'href="https://github.com/{user.github_username}"' in page.text
    assert "GitHub 계정" not in page.text
    assert avatar.status_code == 307
    assert (
        avatar.headers["location"]
        == f"https://avatars.githubusercontent.com/u/{user.github_id}?v=4&s=160"
    )
    assert avatar.headers["cache-control"] == "public, max-age=3600"
    assert avatar.headers["referrer-policy"] == "no-referrer"


def test_아바타는_현재_버전_URL에서만_캐시한다(client, login, make_user):
    user = make_user()
    login(user)

    future = client.get(
        f"/users/{user.id}/avatar?v=1",
        follow_redirects=False,
    )
    missing = client.get(
        f"/users/{user.id}/avatar",
        follow_redirects=False,
    )

    for response in (future, missing):
        assert response.status_code == 307
        assert response.headers["location"] == f"/users/{user.id}/avatar?v=0"
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("format_", "content_type"),
    [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")],
)
def test_프로필_사진을_WebP로_정규화해_저장한다(
    client, login, make_user, db, format_, content_type
):
    user = make_user()
    login(user)
    csrf_token = _csrf_token(client.get("/me/profile").text)

    response = client.post(
        "/me/profile/avatar",
        data={"csrf_token": csrf_token},
        files={"avatar": (f"avatar.{format_.lower()}", _image_bytes(format_), content_type)},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/me/profile"
    db.expire_all()
    stored_user = db.get(User, user.id)
    stored_image = db.get(ProfileImage, user.id)
    assert stored_user is not None
    assert stored_user.avatar_version == 1
    assert stored_image is not None
    assert stored_image.content_type == "image/webp"
    assert len(stored_image.image_data) <= 128 * 1024
    with Image.open(BytesIO(stored_image.image_data)) as normalized:
        assert normalized.format == "WEBP"
        assert normalized.size == (256, 256)

    image_response = client.get(f"/users/{user.id}/avatar?v=1")
    assert image_response.status_code == 200
    assert image_response.headers["content-type"] == "image/webp"
    assert image_response.headers["cache-control"].endswith("immutable")
    assert image_response.content == stored_image.image_data

    rendered = client.get("/me/profile")
    assert f'src="/users/{user.id}/avatar?v=1"' in rendered.text
    assert "base64," not in rendered.text
    assert "GitHub 사진으로 되돌리기" in rendered.text


def test_64KiB보다_큰_사진도_프로필_경로에서만_처리한다(
    client, login, make_user, db
):
    user = make_user()
    login(user)
    csrf_token = _csrf_token(client.get("/me/profile").text)
    noisy = Image.effect_noise((512, 512), 100).convert("L")
    output = BytesIO()
    noisy.save(output, format="PNG")
    image_data = output.getvalue()
    assert len(image_data) > 64 * 1024

    response = client.post(
        "/me/profile/avatar",
        data={"csrf_token": csrf_token},
        files={"avatar": ("noise.png", image_data, "image/png")},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert db.get(ProfileImage, user.id) is not None


def test_위장_파일과_용량_초과는_저장하지_않는다(
    client, login, make_user, db
):
    user = make_user()
    login(user)
    csrf_token = _csrf_token(client.get("/me/profile").text)

    disguised = client.post(
        "/me/profile/avatar",
        data={"csrf_token": csrf_token},
        files={"avatar": ("fake.png", b"<svg></svg>", "image/png")},
    )
    oversized = client.post(
        "/me/profile/avatar",
        data={"csrf_token": csrf_token},
        files={
            "avatar": (
                "large.png",
                _image_bytes() + b"x" * (2 * 1024 * 1024),
                "image/png",
            )
        },
    )

    assert disguised.status_code == 400
    assert "손상되었거나 지원하지 않는 이미지" in disguised.text
    assert oversized.status_code == 400
    assert "2MB 이하" in oversized.text
    assert db.get(ProfileImage, user.id) is None


def test_과도한_해상도는_전체_디코딩_전에_거부한다(
    client, login, make_user, db
):
    user = make_user()
    login(user)
    csrf_token = _csrf_token(client.get("/me/profile").text)
    oversized_pixels = _image_bytes(size=(4_100, 4_000))
    assert len(oversized_pixels) < 2 * 1024 * 1024

    response = client.post(
        "/me/profile/avatar",
        data={"csrf_token": csrf_token},
        files={"avatar": ("huge.png", oversized_pixels, "image/png")},
    )

    assert response.status_code == 400
    assert "1,600만 픽셀 이하" in response.text
    assert db.get(ProfileImage, user.id) is None


def test_프로필_사진_초기화는_GitHub_사진으로_되돌린다(
    client, login, make_user, db
):
    user = make_user()
    login(user)
    csrf_token = _csrf_token(client.get("/me/profile").text)
    upload = client.post(
        "/me/profile/avatar",
        data={"csrf_token": csrf_token},
        files={"avatar": ("avatar.png", _image_bytes(), "image/png")},
        follow_redirects=False,
    )
    assert upload.status_code == 303

    csrf_token = _csrf_token(client.get("/me/profile").text)
    reset = client.post(
        "/me/profile/avatar/reset",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )

    assert reset.status_code == 303
    db.expire_all()
    stored_user = db.get(User, user.id)
    assert stored_user is not None
    assert stored_user.avatar_version == 2
    assert db.get(ProfileImage, user.id) is None
    default_avatar = client.get(
        f"/users/{user.id}/avatar?v=2", follow_redirects=False
    )
    assert default_avatar.status_code == 307


def test_프로필_사진_변경은_CSRF_없이_거부한다(client, login, make_user):
    user = make_user()
    login(user)

    response = client.post(
        "/me/profile/avatar",
        files={"avatar": ("avatar.png", _image_bytes(), "image/png")},
    )
    reset = client.post("/me/profile/avatar/reset")

    assert response.status_code == 403
    assert reset.status_code == 403


def test_존재하지_않는_사용자_사진은_404(client):
    assert client.get("/users/999999/avatar").status_code == 404


def test_GitHub_아바타_URL은_공식_호스트만_허용한다():
    assert (
        normalize_github_avatar_url(
            "https://avatars.githubusercontent.com/u/42?v=4#ignored"
        )
        == "https://avatars.githubusercontent.com/u/42?v=4"
    )
    assert normalize_github_avatar_url("https://avatars.githubusercontent.com.evil.example/u/42") is None
    assert normalize_github_avatar_url("javascript:alert(1)") is None
    assert normalize_github_avatar_url("https://user@avatars.githubusercontent.com/u/42") is None
