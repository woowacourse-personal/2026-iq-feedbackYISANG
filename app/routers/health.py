from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db

router = APIRouter(tags=["health"])


@router.get("/healthz", include_in_schema=False)
def healthcheck():
    """프로세스가 HTTP 요청을 받을 수 있는지 확인한다."""
    return {"status": "ok"}


@router.get("/readyz", include_in_schema=False)
def readiness_check(db: Session = Depends(get_db)):
    """트래픽을 받기 전에 DB 연결까지 확인한다."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status": "not_ready"}, status_code=503)
    return {"status": "ready"}
