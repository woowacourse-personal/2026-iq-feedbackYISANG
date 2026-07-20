from fastapi import APIRouter, Depends, Request

from app.dependencies import get_current_user
from app.models import User
from app.templating import templates

router = APIRouter()


@router.get("/")
def index(request: Request, user: User | None = Depends(get_current_user)):
    return templates.TemplateResponse(request, "index.html", {"user": user})
