from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_user
from app.models import User
from app.services import submissions as submission_service
from app.services.submissions import SubmissionError
from app.services.vibes import InsufficientVibesError
from app.templating import templates

router = APIRouter(prefix="/submissions")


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
