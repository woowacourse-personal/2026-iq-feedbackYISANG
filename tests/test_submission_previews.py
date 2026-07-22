from datetime import UTC, datetime, timedelta
from html import escape
from io import BytesIO
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.models import Submission, SubmissionPreview
from app.services import submission_previews, submissions


def _png_bytes(
    *,
    size: tuple[int, int] = (640, 360),
    color: tuple[int, int, int] = (210, 38, 31),
) -> bytes:
    image = Image.new("RGB", size, color)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _create_submission(db, make_user):
    user = make_user(balance=3)
    return submissions.create_submission(
        db,
        requester=user,
        url="https://preview.example.com/path?a=1&b=2",
        title="미리보기 서비스",
        description="URL만 등록해도 화면이 보이는지 확인합니다.",
    )


def test_캡처_제공자에는_인코딩된_URL만_전달한다():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "image/png", "thum_status_code": "200"},
            content=_png_bytes(),
        )

    client = _mock_client(handler)
    data, content_type = submission_previews.download_screenshot(
        "https://service.example.com/path?a=1&b=2", client=client
    )
    client.close()

    assert data.startswith(b"\x89PNG")
    assert content_type == "image/png"
    assert len(seen) == 1
    request = seen[0]
    assert request.url.scheme == "https"
    assert request.url.host == "image.thum.io"
    assert request.url.path == "/get/width/1200/crop/675/noanimate/"
    assert parse_qs(request.url.query.decode())["url"] == [
        "https://service.example.com/path?a=1&b=2"
    ]


@pytest.mark.parametrize("status_code", [301, 302, 307, 308])
def test_캡처_제공자의_리다이렉트는_따라가지_않는다(status_code):
    client = _mock_client(
        lambda request: httpx.Response(
            status_code,
            headers={"location": "https://evil.example/image.png"},
        )
    )

    with pytest.raises(
        submission_previews.PreviewCaptureError, match="provider_redirect"
    ):
        submission_previews.download_screenshot(
            "https://service.example.com", client=client
        )
    client.close()


def test_캡처_응답의_형식과_용량을_검증한다():
    wrong_type = _mock_client(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b"<html></html>",
        )
    )
    oversized = _mock_client(
        lambda request: httpx.Response(
            200,
            headers={
                "content-type": "image/png",
                "content-length": str(
                    submission_previews.MAX_PROVIDER_IMAGE_BYTES + 1
                ),
            },
        )
    )

    with pytest.raises(
        submission_previews.PreviewCaptureError, match="provider_invalid_type"
    ):
        submission_previews.download_screenshot(
            "https://service.example.com", client=wrong_type
        )
    with pytest.raises(
        submission_previews.PreviewCaptureError, match="provider_image_too_large"
    ):
        submission_previews.download_screenshot(
            "https://service.example.com", client=oversized
        )
    wrong_type.close()
    oversized.close()


def test_캡처를_16대9_WebP로_정규화한다():
    normalized = submission_previews.normalize_screenshot(
        _png_bytes(size=(900, 1200)), "image/png"
    )

    assert len(normalized) <= submission_previews.MAX_STORED_PREVIEW_BYTES
    with Image.open(BytesIO(normalized)) as image:
        assert image.format == "WEBP"
        assert image.size == (1200, 675)
        assert getattr(image, "n_frames", 1) == 1


def test_요청과_pending_미리보기는_같은_트랜잭션으로_생성한다(
    db, make_user
):
    submission = _create_submission(db, make_user)

    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    assert preview.status == "pending"
    assert preview.version == 0
    assert preview.attempt_count == 0
    assert preview.image_data is None


def test_백그라운드_캡처_성공은_자체_WebP로_저장하고_멱등이다(
    db, make_user
):
    submission = _create_submission(db, make_user)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            headers={"content-type": "image/png", "thum_status_code": "200"},
            content=_png_bytes(),
        )

    client = _mock_client(handler)
    assert submission_previews.process_submission_preview(
        submission.id, client=client, force=True
    )
    assert not submission_previews.process_submission_preview(
        submission.id, client=client, force=True
    )
    client.close()

    db.expire_all()
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    assert preview.status == "ready"
    assert preview.version == 1
    assert preview.attempt_count == 1
    assert preview.content_type == "image/webp"
    assert preview.source_kind == "screenshot"
    assert preview.last_error_code is None
    assert preview.image_data is not None
    assert len(preview.image_data) <= 512 * 1024
    assert calls == 1


def test_일시적_실패는_재시도하고_세번째에_종료한다(db, make_user):
    submission = _create_submission(db, make_user)
    client = _mock_client(lambda request: httpx.Response(503))

    for attempt in range(1, 4):
        assert not submission_previews.process_submission_preview(
            submission.id, client=client, force=True
        )
        db.expire_all()
        preview = db.get(SubmissionPreview, submission.id)
        assert preview is not None
        assert preview.attempt_count == attempt
        if attempt < 3:
            assert preview.status == "pending"
            assert preview.next_attempt_at is not None
            preview.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
            db.commit()
        else:
            assert preview.status == "failed"
            assert preview.next_attempt_at is None
    client.close()


def test_세번째_작업이_중단돼도_lease_만료_후_failed로_종료한다(
    db, make_user
):
    submission = _create_submission(db, make_user)
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    preview.status = "processing"
    preview.attempt_count = 3
    preview.updated_at = (
        datetime.now(UTC) - submission_previews.PROCESSING_LEASE - timedelta(seconds=1)
    )
    db.commit()
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, headers={"content-type": "image/png"}, content=_png_bytes())

    client = _mock_client(handler)
    assert not submission_previews.process_submission_preview(
        submission.id, client=client, force=True
    )
    client.close()

    db.expire_all()
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    assert preview.status == "failed"
    assert preview.last_error_code == "processing_lease_expired"
    assert calls == 0


def test_오래된_worker는_새_claim의_결과를_덮지_않는다(db, make_user):
    submission = _create_submission(db, make_user)
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    preview.status = "processing"
    preview.attempt_count = 2
    db.commit()
    stale_job = submission_previews.PreviewJob(
        submission_id=submission.id,
        target_url=submission.url,
        attempt_count=1,
    )

    submission_previews._save_success(
        stale_job,
        submission_previews.normalize_screenshot(_png_bytes(), "image/png"),
        now=datetime.now(UTC),
    )
    submission_previews._save_failure(
        stale_job,
        submission_previews.PreviewCaptureError("stale_failure"),
        now=datetime.now(UTC),
    )

    db.expire_all()
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    assert preview.status == "processing"
    assert preview.attempt_count == 2
    assert preview.image_data is None
    assert preview.last_error_code is None


def test_preview_행이_없는_배포_전환_요청도_복구한다(db, make_user):
    requester = make_user(balance=0)
    submission = Submission(
        requester_id=requester.id,
        url="https://legacy.example.com",
        title="전환 중 생성된 요청",
        description="이전 앱과 새 migration 사이에 만들어진 요청을 가정합니다.",
    )
    db.add(submission)
    db.commit()
    assert db.get(SubmissionPreview, submission.id) is None

    created_ids = submission_previews.reconcile_missing_preview_rows(db, limit=20)
    db.commit()

    assert submission.id in created_ids
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    assert preview.status == "pending"


def test_미리보기_이미지는_버전_URL에서만_불변_캐시한다(db, make_user):
    submission = _create_submission(db, make_user)
    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    preview.status = "ready"
    preview.version = 1
    preview.content_type = "image/webp"
    preview.source_kind = "screenshot"
    preview.image_data = submission_previews.normalize_screenshot(
        _png_bytes(), "image/png"
    )
    db.commit()

    with TestClient(app) as client:
        current = client.get(f"/submissions/{submission.id}/preview?v=1")
        future = client.get(
            f"/submissions/{submission.id}/preview?v=2", follow_redirects=False
        )
        missing_version = client.get(
            f"/submissions/{submission.id}/preview", follow_redirects=False
        )
        not_modified = client.get(
            f"/submissions/{submission.id}/preview?v=1",
            headers={"If-None-Match": current.headers["etag"]},
        )

    assert current.status_code == 200
    assert current.headers["content-type"] == "image/webp"
    assert current.headers["cache-control"].endswith("immutable")
    assert current.content == preview.image_data
    for response in (future, missing_version):
        assert response.status_code == 307
        assert response.headers["location"].endswith(
            f"/submissions/{submission.id}/preview?v=1"
        )
        assert response.headers["cache-control"] == "no-store"
    assert not_modified.status_code == 304
    assert not_modified.headers["etag"] == current.headers["etag"]


def test_pending과_없는_미리보기는_캐시하지_않는다(db, make_user):
    submission = _create_submission(db, make_user)

    with TestClient(app) as client:
        pending = client.get(f"/submissions/{submission.id}/preview?v=0")
        missing = client.get("/submissions/999999/preview?v=0")

    for response in (pending, missing):
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"


def test_캡처_기능을_끄면_pending_미리보기를_poll하지_않는다(
    db, make_user, monkeypatch
):
    submission = _create_submission(db, make_user)
    monkeypatch.setattr(
        submission_previews.settings, "site_preview_capture_enabled", False
    )

    with TestClient(app) as client:
        page = client.get("/")

    assert page.status_code == 200
    assert "service-preview__fallback" in page.text
    assert f"/submissions/{submission.id}/preview/media" not in page.text


def test_pending_미리보기_조각은_제한적으로_poll하고_ready에서_멈춘다(
    db, make_user, monkeypatch
):
    submission = _create_submission(db, make_user)
    monkeypatch.setattr(
        submission_previews.settings, "site_preview_capture_enabled", True
    )
    monkeypatch.setattr(
        submission_previews,
        "process_submission_preview",
        lambda submission_id: False,
    )
    with TestClient(app) as client:
        pending = client.get(
            f"/submissions/{submission.id}/preview/media?poll=1"
        )
        final_pending = client.get(
            f"/submissions/{submission.id}/preview/media?poll=30"
        )

    assert pending.status_code == 200
    assert pending.headers["cache-control"] == "no-store"
    assert f"/submissions/{submission.id}/preview/media?poll=2" in pending.text
    assert 'hx-trigger="load delay:2s"' in pending.text
    assert "hx-trigger" not in final_pending.text

    preview = db.get(SubmissionPreview, submission.id)
    assert preview is not None
    preview.status = "ready"
    preview.version = 1
    preview.content_type = "image/webp"
    preview.source_kind = "screenshot"
    preview.image_data = submission_previews.normalize_screenshot(
        _png_bytes(), "image/png"
    )
    db.commit()

    with TestClient(app) as client:
        ready = client.get(
            f"/submissions/{submission.id}/preview/media?poll=2"
        )

    assert ready.status_code == 200
    assert f'src="/submissions/{submission.id}/preview?v=1"' in ready.text
    assert "hx-trigger" not in ready.text


def test_게시판은_ready_이미지와_pending_폴백을_구분한다(
    db, make_user, monkeypatch
):
    ready_submission = _create_submission(db, make_user)
    pending_user = make_user(balance=3)
    pending_submission = submissions.create_submission(
        db,
        requester=pending_user,
        url="https://pending.example.com",
        title="준비 중인 서비스",
        description="캡처 전에는 깨진 이미지 대신 기본 프레임을 보여줍니다.",
    )
    preview = db.get(SubmissionPreview, ready_submission.id)
    assert preview is not None
    preview.status = "ready"
    preview.version = 1
    preview.content_type = "image/webp"
    preview.source_kind = "screenshot"
    preview.image_data = submission_previews.normalize_screenshot(
        _png_bytes(), "image/png"
    )
    db.commit()
    monkeypatch.setattr(
        submission_previews.settings, "site_preview_capture_enabled", True
    )
    monkeypatch.setattr(
        submission_previews,
        "process_submission_preview",
        lambda submission_id: False,
    )

    with TestClient(app) as client:
        page = client.get("/")

    assert page.status_code == 200
    assert (
        f'src="/submissions/{ready_submission.id}/preview?v=1"' in page.text
    )
    assert 'width="1200" height="675" loading="lazy" decoding="async"' in page.text
    assert f'href="{escape(ready_submission.url, quote=True)}"' in page.text
    assert ready_submission.url not in page.text.split("src=", 1)[1].split(">", 1)[0]
    assert pending_submission.title in page.text
    assert "service-preview__fallback" in page.text
    assert "사이트 방문하기" in page.text
    assert f"/submissions/{pending_submission.id}/preview/media?poll=1" in page.text
    assert 'hx-trigger="intersect once delay:2s"' in page.text

    pending_preview = db.get(SubmissionPreview, pending_submission.id)
    assert pending_preview is not None
    pending_preview.status = "ready"
    pending_preview.version = 1
    pending_preview.content_type = "image/webp"
    pending_preview.source_kind = "screenshot"
    pending_preview.image_data = submission_previews.normalize_screenshot(
        _png_bytes(color=(12, 12, 12)), "image/png"
    )
    db.commit()

    with TestClient(app) as client:
        refreshed = client.get(
            f"/submissions/{pending_submission.id}/preview/media?poll=1"
        )

    assert refreshed.status_code == 200
    assert f'src="/submissions/{pending_submission.id}/preview?v=1"' in refreshed.text
    assert "hx-trigger" not in refreshed.text
