from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.config import settings
from app.dependencies import require_user
from app.flash import flash
from app.models import Response, Submission, User
from app.services import expiration, reputation, review_attempts, submission_previews
from app.services import submissions as submission_service
from app.services.reputation import (
    DuplicateRatingError,
    RatingError,
    RatingNotFoundError,
    RatingPermissionError,
)
from app.services.submissions import SubmissionError
from app.services.expiration import SubmissionClosureError
from app.services.vibes import InsufficientVibesError
from app.templating import templates

router = APIRouter(prefix="/submissions")


@router.get("")
def submissions_index():
    # 폼 에러 재렌더 후 주소가 /submissions로 남았을 때(새로고침 등) 게시판으로 보낸다.
    return RedirectResponse("/", status_code=303)


@router.get("/new")
def new_submission_form(request: Request, user: User = Depends(require_user)):
    return templates.TemplateResponse(
        request,
        "submissions/new.html",
        {
            "user": user,
            "error": None,
            "form": {"request_key": str(uuid4())},
        },
    )


@router.post("")
def create_submission(
    request: Request,
    background_tasks: BackgroundTasks,
    url: str = Form(""),
    title: str = Form(""),
    description: str = Form(""),
    request_key: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    try:
        submission = submission_service.create_submission(
            db,
            requester=user,
            url=url,
            title=title,
            description=description,
            request_key=request_key or str(uuid4()),
        )
    except InsufficientVibesError:
        db.rollback()
        error = "날개가 부족합니다. 다른 요청에 응답하고 날개를 모아보세요."
    except SubmissionError as e:
        db.rollback()
        error = str(e)
    else:
        if settings.site_preview_capture_enabled:
            background_tasks.add_task(
                submission_previews.process_submission_preview, submission.id
            )
        flash(request, "요청이 등록됐습니다. 날개 3개를 사용했어요. 응답 3건이 모이면 완료돼요.")
        return RedirectResponse(f"/submissions/{submission.id}/result", status_code=303)

    return templates.TemplateResponse(
        request,
        "submissions/new.html",
        {
            "user": user,
            "error": error,
            "form": {
                "url": url,
                "title": title,
                "description": description,
                "request_key": str(uuid4()),
            },
        },
    )


def _get_submission_or_404(db: Session, submission_id: int) -> Submission:
    submission = db.get(Submission, submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="존재하지 않는 요청입니다.")
    return submission


@router.get("/{submission_id}/respond")
def respond_form(
    submission_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    submission = _get_submission_or_404(db, submission_id)
    expiration_result = expiration.expire_submission(
        db, submission_id=submission.id
    )
    submission = expiration_result.submission
    blocked = submission_service.why_cannot_respond(
        db, submission=submission, responder=user
    )
    if blocked is not None:
        flash(request, blocked, "error")
        return RedirectResponse("/", status_code=303)
    attempt = review_attempts.get_or_create_attempt(
        db, submission_id=submission.id, reviewer_id=user.id
    )
    db.commit()
    return templates.TemplateResponse(
        request,
        "submissions/respond.html",
        {
            "user": user,
            "submission": submission,
            "attempt": attempt,
            "error": None,
            "form": {},
        },
    )


@router.post("/{submission_id}/visit")
def visit_submission_target(
    submission_id: int,
    request: Request,
    attempt_id: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """방문을 기록한 뒤 same-origin 자동 전환 문서로 외부 서비스를 연다."""
    submission = _get_submission_or_404(db, submission_id)
    blocked = submission_service.why_cannot_respond(
        db, submission=submission, responder=user
    )
    if blocked is not None:
        flash(request, blocked, "error")
        return RedirectResponse("/", status_code=303)
    try:
        review_attempts.mark_target_opened(
            db,
            attempt_id=attempt_id,
            submission_id=submission.id,
            reviewer_id=user.id,
        )
    except review_attempts.ReviewAttemptError as exc:
        db.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(
            f"/submissions/{submission.id}/respond", status_code=303
        )
    db.commit()
    # CSP form-action 'self'를 유지하면서 외부 POST 리다이렉트의 브라우저별
    # 차이를 피한다. target=_blank 탭은 개입 없이 등록 URL로 즉시 전환된다.
    response = templates.TemplateResponse(
        request,
        "submissions/visit.html",
        {"user": user, "submission": submission},
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.post("/{submission_id}/respond")
def submit_response(
    submission_id: int,
    request: Request,
    answer_1: str = Form(""),
    score: int = Form(0),
    reason: str = Form(""),
    price_opinion: str = Form(""),
    attempt_id: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    try:
        submission_service.submit_response(
            db,
            submission_id=submission_id,
            responder=user,
            answer_1=answer_1,
            score=score,
            reason_text=reason,
            price_opinion=price_opinion,
            review_attempt_id=attempt_id,
        )
    except SubmissionError as e:
        db.rollback()
        submission = _get_submission_or_404(db, submission_id)
        blocked = submission_service.why_cannot_respond(
            db, submission=submission, responder=user
        )
        if blocked is not None:
            flash(request, blocked, "error")
            return RedirectResponse("/", status_code=303)
        attempt = review_attempts.get_or_create_attempt(
            db, submission_id=submission.id, reviewer_id=user.id
        )
        db.commit()
        return templates.TemplateResponse(
            request,
            "submissions/respond.html",
            {
                "user": user,
                "submission": submission,
                "attempt": attempt,
                "error": str(e),
                "form": {
                    "answer_1": answer_1,
                    "score": score,
                    "reason": reason,
                    "price_opinion": price_opinion,
                },
            },
        )
    flash(request, "응답이 등록됐습니다. 날개 1개를 받았어요.")
    return RedirectResponse("/", status_code=303)


@router.post("/{submission_id}/cancel")
def cancel_submission(
    submission_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    submission = _get_submission_or_404(db, submission_id)
    if submission.requester_id != user.id:
        raise HTTPException(status_code=403, detail="요청자 본인만 취소할 수 있습니다.")
    try:
        result = expiration.cancel_submission(
            db, submission_id=submission_id, requester_id=user.id
        )
    except SubmissionClosureError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        if result.changed:
            flash(
                request,
                f"요청을 취소하고 사용하지 않은 날개 {result.refund_amount}개를 돌려드렸어요.",
                "info",
            )
        else:
            flash(request, "이미 닫힌 요청입니다.", "info")
    return RedirectResponse(f"/submissions/{submission_id}/result", status_code=303)


@router.post("/{submission_id}/responses/{response_id}/rating")
def rate_response_quality(
    submission_id: int,
    response_id: int,
    request: Request,
    quality_score: int = Form(0),
    quality_reason: str = Form(""),
    quality_comment: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """요청자가 도착한 응답의 유용성과 구체성을 한 번 평가한다."""
    try:
        reputation.rate_response(
            db,
            submission_id=submission_id,
            response_id=response_id,
            rater=user,
            score=quality_score,
            reason_code=quality_reason,
            comment=quality_comment,
        )
    except RatingPermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RatingNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DuplicateRatingError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RatingError as exc:
        db.rollback()
        flash(request, str(exc), "error")
    else:
        flash(
            request,
            "응답 품질 평가가 반영됐습니다. 긍정·부정이 아닌 유용성을 평가해요.",
        )
    return RedirectResponse(f"/submissions/{submission_id}/result", status_code=303)


@router.get("/{submission_id}/result")
def result_page(
    submission_id: int,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    submission = _get_submission_or_404(db, submission_id)
    if submission.requester_id != user.id:
        raise HTTPException(
            status_code=403, detail="요청자 본인만 결과를 볼 수 있습니다."
        )
    submission = expiration.expire_submission(
        db, submission_id=submission.id
    ).submission
    responses = db.scalars(
        select(Response)
        .options(joinedload(Response.quality_rating))
        .where(Response.submission_id == submission.id)
        .order_by(Response.created_at)
    ).all()
    avg_score = (
        round(sum(r.answer_2_interest_score for r in responses) / len(responses), 1)
        if responses
        else None
    )
    score_counts = {score: 0 for score in range(5, 0, -1)}
    for r in responses:
        score_counts[r.answer_2_interest_score] += 1
    price_opinions = [
        r.answer_3_price_sensitivity
        for r in responses
        if r.answer_3_price_sensitivity
    ]
    return templates.TemplateResponse(
        request,
        "submissions/result.html",
        {
            "user": user,
            "submission": submission,
            "responses": responses,
            "avg_score": avg_score,
            "score_counts": score_counts,
            "price_opinions": price_opinions,
            "quality_reasons": reputation.QUALITY_REASON_LABELS,
        },
    )
