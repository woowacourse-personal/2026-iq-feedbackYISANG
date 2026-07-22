from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.config import settings
from app.database import get_db
from app.dependencies import (
    account_reputation_context,
    get_current_user,
    require_user,
)
from app.models import Response, Submission, SubmissionStatus, User, VibesLedger
from app.services import expiration, reputation, submission_previews
from app.templating import templates

router = APIRouter()

VIBES_REASON_LABELS = {
    "signup_bonus": "가입 보너스",
    "submission_cost": "피드백 요청 등록",
    "response_reward": "응답 보상",
    "submission_refund": "미사용 응답 환불",
}


@router.get("/")
def index(
    request: Request,
    background_tasks: BackgroundTasks,
    filter_: str = Query("all", alias="filter"),
    sort: str = Query("latest"),
    user: User | None = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 예약 작업 사이에도 만료된 요청이 게시판에 남지 않도록 작은 배치를
    # 먼저 정리한다. 각 요청의 상태 변경과 환불은 expiration 서비스에서
    # 한 트랜잭션으로 처리된다.
    expiration.expire_due_submissions(db, limit=5)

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
        .options(
            joinedload(Submission.requester),
            selectinload(Submission.preview),
        )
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
    if settings.site_preview_capture_enabled:
        reconciled = submission_previews.reconcile_missing_preview_rows(db, limit=20)
        if reconciled:
            db.commit()
        for submission_id in submission_previews.due_preview_ids(db, limit=2):
            background_tasks.add_task(
                submission_previews.process_submission_preview, submission_id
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
    context = {
        "user": user,
        "boards": boards,
        "filter": filter_,
        "sort": sort,
    }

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
        .options(selectinload(Submission.preview))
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
    reputation_summary = reputation.profile_summary(db, user_id=user.id)
    request.state.account_reputation = account_reputation_context(
        state=reputation_summary["state"],
        quality_score=reputation_summary["quality_score"],
    )
    low_quality_feedback = reputation.recent_low_feedback(db, user_id=user.id)
    return templates.TemplateResponse(
        request,
        "me.html",
        {
            "user": user,
            "my_submissions": my_submissions,
            "my_responses": my_responses,
            "ledger": ledger,
            "reason_labels": VIBES_REASON_LABELS,
            "low_quality_feedback": low_quality_feedback,
            "quality_reason_labels": reputation.QUALITY_REASON_LABELS,
        },
    )
