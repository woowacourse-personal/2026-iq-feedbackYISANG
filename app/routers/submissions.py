from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_user
from app.flash import flash
from app.models import Response, Submission, User
from app.services import submissions as submission_service
from app.services.submissions import SubmissionError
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
        request, "submissions/new.html", {"user": user, "error": None, "form": {}}
    )


@router.post("")
def create_submission(
    request: Request,
    url: str = Form(""),
    title: str = Form(""),
    description: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    try:
        submission = submission_service.create_submission(
            db, requester=user, url=url, title=title, description=description
        )
    except InsufficientVibesError:
        db.rollback()
        error = "Vibes 잔액이 부족합니다. 다른 요청에 응답하고 Vibes를 모아보세요."
    except SubmissionError as e:
        db.rollback()
        error = str(e)
    else:
        flash(request, "요청이 등록됐습니다 (⚡-3). 응답 3건이 모이면 완료돼요.")
        return RedirectResponse(f"/submissions/{submission.id}/result", status_code=303)

    return templates.TemplateResponse(
        request,
        "submissions/new.html",
        {
            "user": user,
            "error": error,
            "form": {"url": url, "title": title, "description": description},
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
    blocked = submission_service.why_cannot_respond(
        db, submission=submission, responder=user
    )
    if blocked is not None:
        flash(request, blocked, "error")
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request,
        "submissions/respond.html",
        {"user": user, "submission": submission, "error": None, "form": {}},
    )


@router.post("/{submission_id}/respond")
def submit_response(
    submission_id: int,
    request: Request,
    answer_1: str = Form(""),
    score: int = Form(0),
    reason: str = Form(""),
    price_opinion: str = Form(""),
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
        )
    except SubmissionError as e:
        db.rollback()
        submission = _get_submission_or_404(db, submission_id)
        return templates.TemplateResponse(
            request,
            "submissions/respond.html",
            {
                "user": user,
                "submission": submission,
                "error": str(e),
                "form": {
                    "answer_1": answer_1,
                    "score": score,
                    "reason": reason,
                    "price_opinion": price_opinion,
                },
            },
        )
    flash(request, "응답이 등록됐습니다! ⚡+1 적립")
    return RedirectResponse("/", status_code=303)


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
    responses = db.scalars(
        select(Response)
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
        },
    )
