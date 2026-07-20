from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user, require_user
from app.models import Response, Submission, SubmissionStatus, User, VibesLedger
from app.templating import templates

router = APIRouter()

VIBES_REASON_LABELS = {
    "signup_bonus": "가입 보너스",
    "submission_cost": "피드백 요청 등록",
    "response_reward": "응답 보상",
}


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


@router.get("/me")
def my_page(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    response_count = (
        select(func.count(Response.id))
        .where(Response.submission_id == Submission.id)
        .scalar_subquery()
    )
    my_submissions = db.execute(
        select(Submission, response_count.label("count"))
        .where(Submission.requester_id == user.id)
        .order_by(Submission.created_at.desc())
    ).all()
    my_responses = db.scalars(
        select(Response)
        .options(joinedload(Response.submission))
        .where(Response.responder_id == user.id)
        .order_by(Response.created_at.desc())
    ).all()
    ledger = db.scalars(
        select(VibesLedger)
        .where(VibesLedger.user_id == user.id)
        .order_by(VibesLedger.created_at.desc(), VibesLedger.id.desc())
        .limit(20)
    ).all()
    return templates.TemplateResponse(
        request,
        "me.html",
        {
            "user": user,
            "my_submissions": my_submissions,
            "my_responses": my_responses,
            "ledger": ledger,
            "reason_labels": VIBES_REASON_LABELS,
        },
    )
