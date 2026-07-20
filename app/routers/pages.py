from fastapi import APIRouter, Depends, Query, Request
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
    filter_: str = Query("all", alias="filter"),
    sort: str = Query("latest"),
    user: User | None = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if filter_ not in ("all", "available"):
        filter_ = "all"
    if sort not in ("latest", "closing"):
        sort = "latest"

    response_count = (
        select(func.count(Response.id))
        .where(Response.submission_id == Submission.id)
        .scalar_subquery()
    )
    stmt = (
        select(Submission, response_count.label("count"))
        .options(joinedload(Submission.requester))
        .where(
            Submission.status.in_(
                [SubmissionStatus.pending, SubmissionStatus.collecting]
            )
        )
    )

    responded_ids: set[int] = set()
    if user is not None:
        responded_ids = set(
            db.scalars(
                select(Response.submission_id).where(Response.responder_id == user.id)
            )
        )

    if filter_ == "available" and user is not None:
        stmt = stmt.where(Submission.requester_id != user.id)
        if responded_ids:
            stmt = stmt.where(Submission.id.notin_(responded_ids))

    if sort == "closing":
        # 마감 임박순: 응답이 많이 모인 것부터
        stmt = stmt.order_by(response_count.desc(), Submission.created_at.asc())
    else:
        stmt = stmt.order_by(Submission.created_at.desc())

    rows = db.execute(stmt).all()
    boards = [
        {
            "submission": submission,
            "count": count,
            "is_mine": user is not None and submission.requester_id == user.id,
            "responded": submission.id in responded_ids,
        }
        for submission, count in rows
    ]
    context = {"user": user, "boards": boards, "filter": filter_, "sort": sort}

    # 필터 버튼의 hx-get 요청이면 게시판 부분만 갈아끼운다.
    # (hx-boost 내비게이션은 HX-Boosted 헤더가 붙으므로 전체 페이지 유지)
    is_partial = (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-Boosted") != "true"
    )
    template_name = "partials/board.html" if is_partial else "index.html"
    return templates.TemplateResponse(request, template_name, context)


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
