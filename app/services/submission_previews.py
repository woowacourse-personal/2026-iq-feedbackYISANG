"""사이트 캡처를 요청 트랜잭션 밖에서 수집한다.

결과 이미지는 외부 URL을 노출하지 않고 자체 저장한다.
"""

from __future__ import annotations

import logging
import threading
import warnings
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.parse import urlencode

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models import Submission, SubmissionPreview

logger = logging.getLogger(__name__)

SCREENSHOT_PROVIDER_ENDPOINT = (
    "https://image.thum.io/get/width/1200/crop/675/noanimate/"
)
PREVIEW_SIZE = (1200, 675)
MAX_PROVIDER_IMAGE_BYTES = 6 * 1024 * 1024
MAX_PREVIEW_IMAGE_PIXELS = 20_000_000
MAX_STORED_PREVIEW_BYTES = 512 * 1024
MAX_CAPTURE_ATTEMPTS = 3
PROCESSING_LEASE = timedelta(minutes=3)
_RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=10))
_ALLOWED_PROVIDER_TYPES = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}
_CAPTURE_SLOTS = threading.BoundedSemaphore(value=2)


class PreviewCaptureError(RuntimeError):
    def __init__(self, code: str, *, temporary: bool = True) -> None:
        super().__init__(code)
        self.code = code
        self.temporary = temporary


@dataclass(frozen=True)
class PreviewJob:
    submission_id: int
    target_url: str
    attempt_count: int


def ensure_preview_row(db: Session, *, submission: Submission) -> SubmissionPreview:
    """요청 트랜잭션에는 네트워크 작업 없이 pending 행만 만든다."""
    preview = submission.preview
    if preview is None:
        preview = SubmissionPreview(submission_id=submission.id)
        db.add(preview)
        submission.preview = preview
    return preview


def _provider_url(target_url: str) -> str:
    # target_url은 query value로만 인코딩해 provider host/path를 바꿀 수 없게 한다.
    return f"{SCREENSHOT_PROVIDER_ENDPOINT}?{urlencode({'url': target_url})}"


def _read_limited_response(response: httpx.Response) -> bytes:
    content_length = response.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > MAX_PROVIDER_IMAGE_BYTES:
        raise PreviewCaptureError("provider_image_too_large", temporary=False)

    chunks: list[bytes] = []
    received = 0
    for chunk in response.iter_bytes():
        received += len(chunk)
        if received > MAX_PROVIDER_IMAGE_BYTES:
            raise PreviewCaptureError("provider_image_too_large", temporary=False)
        chunks.append(chunk)
    if not chunks:
        raise PreviewCaptureError("provider_empty_image")
    return b"".join(chunks)


def download_screenshot(
    target_url: str,
    *,
    client: httpx.Client | None = None,
) -> tuple[bytes, str]:
    """고정된 캡처 제공자에서만 바이너리를 받아온다.

    사용자 URL을 앱 서버가 직접 방문하지 않아 Railway 내부망을 브라우저에
    노출하지 않는다. 리다이렉트도 허용하지 않아 제공자 호스트 경계를
    지킨다.
    """
    owned_client = client is None
    client_context = (
        httpx.Client(
            timeout=httpx.Timeout(30.0, connect=4.0),
            follow_redirects=False,
            trust_env=False,
            headers={
                "Accept": "image/png,image/jpeg,image/webp",
                "Accept-Encoding": "identity",
                "User-Agent": "FEEDBACK-YISANG-preview/1.0",
            },
        )
        if owned_client
        else nullcontext(client)
    )
    try:
        with client_context as active_client:
            assert active_client is not None
            with active_client.stream("GET", _provider_url(target_url)) as response:
                if response.is_redirect:
                    raise PreviewCaptureError("provider_redirect", temporary=False)
                if response.status_code == 429 or response.status_code >= 500:
                    raise PreviewCaptureError("provider_temporarily_unavailable")
                if response.status_code != 200:
                    raise PreviewCaptureError("provider_rejected_url", temporary=False)
                provider_status = response.headers.get("thum_status_code")
                if provider_status is not None and provider_status != "200":
                    raise PreviewCaptureError("target_capture_failed")
                content_type = response.headers.get("content-type", "").split(";", 1)[0]
                content_type = content_type.strip().lower()
                if content_type not in _ALLOWED_PROVIDER_TYPES:
                    raise PreviewCaptureError("provider_invalid_type", temporary=False)
                return _read_limited_response(response), content_type
    except PreviewCaptureError:
        raise
    except httpx.HTTPError:
        raise PreviewCaptureError("provider_network_error") from None


def normalize_screenshot(data: bytes, declared_content_type: str) -> bytes:
    """캡처를 메타데이터 없는 16:9 WebP로 제한한다."""
    expected_format = _ALLOWED_PROVIDER_TYPES.get(declared_content_type)
    if expected_format is None:
        raise PreviewCaptureError("provider_invalid_type", temporary=False)
    if not data or len(data) > MAX_PROVIDER_IMAGE_BYTES:
        raise PreviewCaptureError("provider_image_too_large", temporary=False)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.format != expected_format:
                    raise PreviewCaptureError("provider_type_mismatch", temporary=False)
                if image.width * image.height > MAX_PREVIEW_IMAGE_PIXELS:
                    raise PreviewCaptureError("provider_pixels_too_large", temporary=False)
                if getattr(image, "n_frames", 1) != 1:
                    raise PreviewCaptureError("provider_animated_image", temporary=False)
                image.verify()

        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as source:
                oriented = ImageOps.exif_transpose(source)
                fitted = ImageOps.fit(
                    oriented,
                    PREVIEW_SIZE,
                    method=Image.Resampling.LANCZOS,
                    centering=(0.5, 0.0),
                )
                if "A" in fitted.getbands():
                    rgba = fitted.convert("RGBA")
                    canvas = Image.new("RGBA", PREVIEW_SIZE, "white")
                    canvas.alpha_composite(rgba)
                    normalized = canvas.convert("RGB")
                else:
                    normalized = fitted.convert("RGB")

                for quality in (82, 74, 66, 58):
                    output = BytesIO()
                    normalized.save(output, format="WEBP", quality=quality, method=6)
                    result = output.getvalue()
                    if len(result) <= MAX_STORED_PREVIEW_BYTES:
                        return result
    except PreviewCaptureError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise PreviewCaptureError("provider_pixels_too_large", temporary=False) from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise PreviewCaptureError("provider_corrupt_image", temporary=False) from None

    raise PreviewCaptureError("preview_normalization_failed", temporary=False)


def _due_condition(now: datetime):
    return or_(
        and_(
            SubmissionPreview.status == "pending",
            SubmissionPreview.attempt_count < MAX_CAPTURE_ATTEMPTS,
            or_(
                SubmissionPreview.next_attempt_at.is_(None),
                SubmissionPreview.next_attempt_at <= now,
            ),
        ),
        and_(
            SubmissionPreview.status == "processing",
            SubmissionPreview.updated_at <= now - PROCESSING_LEASE,
        ),
    )


def due_preview_ids(db: Session, *, limit: int = 2) -> list[int]:
    """페이지 응답 뒤 복구할 작업 ID만 가볍게 찾는다."""
    now = datetime.now(UTC)
    return list(
        db.scalars(
            select(SubmissionPreview.submission_id)
            .where(
                _due_condition(now),
            )
            .order_by(SubmissionPreview.updated_at, SubmissionPreview.submission_id)
            .limit(max(0, min(limit, 10)))
        )
    )


def reconcile_missing_preview_rows(db: Session, *, limit: int = 100) -> list[int]:
    """배포 전환 순간에 preview 없이 생성된 요청도 복구한다."""
    safe_limit = max(0, min(limit, 500))
    if safe_limit == 0:
        return []
    return list(
        db.scalars(
            text(
                "INSERT INTO submission_previews (submission_id) "
                "SELECT submissions.id FROM submissions "
                "LEFT JOIN submission_previews "
                "ON submission_previews.submission_id = submissions.id "
                "WHERE submission_previews.submission_id IS NULL "
                "ORDER BY submissions.id LIMIT :limit "
                "ON CONFLICT (submission_id) DO NOTHING "
                "RETURNING submission_id"
            ),
            {"limit": safe_limit},
        )
    )


def _claim_preview(
    db: Session,
    *,
    submission_id: int | None,
    now: datetime,
) -> PreviewJob | None:
    stmt = (
        select(SubmissionPreview, Submission.url)
        .join(Submission, Submission.id == SubmissionPreview.submission_id)
        .where(_due_condition(now))
        .order_by(SubmissionPreview.updated_at, SubmissionPreview.submission_id)
        .with_for_update(of=SubmissionPreview, skip_locked=True)
        .limit(1)
    )
    if submission_id is not None:
        stmt = stmt.where(SubmissionPreview.submission_id == submission_id)
    row = db.execute(stmt).one_or_none()
    if row is None:
        db.rollback()
        return None

    preview, target_url = row
    if (
        preview.status == "processing"
        and preview.attempt_count >= MAX_CAPTURE_ATTEMPTS
    ):
        preview.status = "failed"
        preview.last_error_code = "processing_lease_expired"
        preview.next_attempt_at = None
        preview.updated_at = now
        db.commit()
        return None
    preview.status = "processing"
    preview.attempt_count += 1
    preview.next_attempt_at = None
    preview.last_error_code = None
    preview.updated_at = now
    db.commit()
    return PreviewJob(preview.submission_id, target_url, preview.attempt_count)


def _save_success(job: PreviewJob, image_data: bytes, *, now: datetime) -> None:
    with SessionLocal() as db:
        preview = db.scalar(
            select(SubmissionPreview)
            .where(SubmissionPreview.submission_id == job.submission_id)
            .with_for_update()
        )
        if (
            preview is None
            or preview.status != "processing"
            or preview.attempt_count != job.attempt_count
        ):
            db.rollback()
            return
        preview.status = "ready"
        preview.version += 1
        preview.content_type = "image/webp"
        preview.image_data = image_data
        preview.source_kind = "screenshot"
        preview.last_error_code = None
        preview.next_attempt_at = None
        preview.updated_at = now
        db.commit()


def _save_failure(job: PreviewJob, error: PreviewCaptureError, *, now: datetime) -> None:
    with SessionLocal() as db:
        preview = db.scalar(
            select(SubmissionPreview)
            .where(SubmissionPreview.submission_id == job.submission_id)
            .with_for_update()
        )
        if (
            preview is None
            or preview.status != "processing"
            or preview.attempt_count != job.attempt_count
        ):
            db.rollback()
            return
        preview.image_data = None
        preview.content_type = None
        preview.source_kind = None
        preview.last_error_code = error.code[:64]
        preview.updated_at = now
        if error.temporary and preview.attempt_count < MAX_CAPTURE_ATTEMPTS:
            preview.status = "pending"
            preview.next_attempt_at = now + _RETRY_DELAYS[preview.attempt_count - 1]
        else:
            preview.status = "failed"
            preview.next_attempt_at = None
        db.commit()


def process_submission_preview(
    submission_id: int | None = None,
    *,
    client: httpx.Client | None = None,
    force: bool = False,
) -> bool:
    """BackgroundTasks와 복구 스크립트가 작업 하나를 선점해 처리한다."""
    if not settings.site_preview_capture_enabled and not force:
        return False
    # 긴 외부 캡처가 AnyIO의 공용 sync thread pool을 잠식하지 않게 한다.
    # 슬롯이 없으면 pending 행을 그대로 두고 다음 복구 작업이 회수한다.
    if not _CAPTURE_SLOTS.acquire(blocking=False):
        return False
    try:
        claimed_at = datetime.now(UTC)
        with SessionLocal() as db:
            job = _claim_preview(db, submission_id=submission_id, now=claimed_at)
        if job is None:
            return False

        try:
            source_data, source_type = download_screenshot(
                job.target_url, client=client
            )
            image_data = normalize_screenshot(source_data, source_type)
        except PreviewCaptureError as exc:
            _save_failure(job, exc, now=datetime.now(UTC))
            logger.warning(
                "site preview capture failed",
                extra={
                    "submission_id": job.submission_id,
                    "error_code": exc.code,
                    "attempt": job.attempt_count,
                },
            )
            return False

        _save_success(job, image_data, now=datetime.now(UTC))
        return True
    finally:
        _CAPTURE_SLOTS.release()


def process_due_previews(*, limit: int = 20, force: bool = False) -> tuple[int, int]:
    if not settings.site_preview_capture_enabled and not force:
        return 0, 0
    attempted = 0
    succeeded = 0
    with SessionLocal() as db:
        reconciled = reconcile_missing_preview_rows(db, limit=max(limit, 20))
        if reconciled:
            db.commit()
    for _ in range(max(0, min(limit, 100))):
        with SessionLocal() as db:
            has_due = bool(due_preview_ids(db, limit=1))
        if not has_due:
            break
        attempted += 1
        succeeded += int(process_submission_preview(force=force))
    return attempted, succeeded
