from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Response, Submission, SubmissionStatus, User
from app.templating import templates

router = APIRouter()


@router.get("/")
def index(
    request: Request,
    user: User | None = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    response_count = (
        select(func.count(Response.id))
        .where(Response.submission_id == Submission.id)
        .scalar_subquery()
    )
    rows = db.execute(
        select(Submission, response_count.label("count"))
        .options(joinedload(Submission.requester))
        .where(
            Submission.status.in_(
                [SubmissionStatus.pending, SubmissionStatus.collecting]
            )
        )
        .order_by(Submission.created_at.desc())
    ).all()

    responded_ids: set[int] = set()
    if user is not None:
        responded_ids = set(
            db.scalars(
                select(Response.submission_id).where(Response.responder_id == user.id)
            )
        )

    boards = [
        {
            "submission": submission,
            "count": count,
            "is_mine": user is not None and submission.requester_id == user.id,
            "responded": submission.id in responded_ids,
        }
        for submission, count in rows
    ]
    return templates.TemplateResponse(
        request, "index.html", {"user": user, "boards": boards}
    )
