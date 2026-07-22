from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.database import get_db
from app.models import Submission, SubmissionPreview
from app.services import submission_previews
from app.templating import templates

router = APIRouter(prefix="/submissions")

_IMMUTABLE_HEADERS = {
    "Cache-Control": "public, max-age=31536000, immutable",
}
_NO_STORE_HEADERS = {
    "Cache-Control": "no-store",
}


@router.get("/{submission_id}/preview/media", name="submission_preview_media")
def submission_preview_media(
    submission_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    poll: int = Query(1, ge=1, le=30),
    db: Session = Depends(get_db),
):
    submission = db.scalar(
        select(Submission)
        .options(selectinload(Submission.preview))
        .where(Submission.id == submission_id)
    )
    if submission is None:
        return Response(status_code=404, headers=_NO_STORE_HEADERS)
    if settings.site_preview_capture_enabled:
        background_tasks.add_task(
            submission_previews.process_submission_preview, submission.id
        )
    response = templates.TemplateResponse(
        request,
        "partials/submission_preview_media.html",
        {"submission": submission, "poll_attempt": poll},
    )
    response.headers.update(_NO_STORE_HEADERS)
    return response


@router.get("/{submission_id}/preview", name="submission_preview")
def submission_preview(
    submission_id: int,
    request: Request,
    v: int | None = Query(None, ge=0),
    db: Session = Depends(get_db),
):
    if db.scalar(select(Submission.id).where(Submission.id == submission_id)) is None:
        return Response(status_code=404, headers=_NO_STORE_HEADERS)

    preview = db.scalar(
        select(SubmissionPreview)
        .where(SubmissionPreview.submission_id == submission_id)
    )
    if preview is None or preview.status != "ready":
        return Response(status_code=404, headers=_NO_STORE_HEADERS)
    if v != preview.version:
        return RedirectResponse(
            f"/submissions/{submission_id}/preview?v={preview.version}",
            status_code=307,
            headers=_NO_STORE_HEADERS,
        )

    etag = f'"submission-preview-{submission_id}-{preview.version}"'
    headers = {**_IMMUTABLE_HEADERS, "ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    image_data = preview.image_data
    if image_data is None:
        return Response(status_code=404, headers=_NO_STORE_HEADERS)
    return Response(
        content=image_data,
        media_type="image/webp",
        headers=headers,
    )
