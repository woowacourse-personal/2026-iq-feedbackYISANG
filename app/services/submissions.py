"""요청(Submission) 도메인 로직."""

import re

from sqlalchemy.orm import Session

from app.models import Submission, User, VibesReason
from app.services import vibes


class SubmissionError(Exception):
    """요청/응답 규칙 위반. 메시지를 사용자에게 그대로 보여준다."""


def create_submission(
    db: Session, *, requester: User, url: str, title: str, description: str
) -> Submission:
    """요청을 생성하고 Vibes 3을 차감한다 (한 트랜잭션).

    잔액이 부족하면 InsufficientVibesError가 올라오며,
    호출자는 예외 시 rollback해야 한다.
    """
    url = (url or "").strip()
    title = (title or "").strip()
    description = (description or "").strip()

    if not re.match(r"^https?://", url):
        raise SubmissionError("URL은 http:// 또는 https:// 로 시작해야 합니다.")
    if len(url) > 2048:
        raise SubmissionError("URL이 너무 깁니다 (최대 2048자).")
    if not title:
        raise SubmissionError("제목을 입력해주세요.")
    if len(title) > 255:
        raise SubmissionError("제목이 너무 깁니다 (최대 255자).")
    if not description:
        raise SubmissionError("설명을 입력해주세요.")

    submission = Submission(
        requester_id=requester.id, url=url, title=title, description=description
    )
    db.add(submission)
    db.flush()
    vibes.apply_delta(
        db,
        user_id=requester.id,
        delta=vibes.SUBMISSION_COST,
        reason=VibesReason.submission_cost,
        ref_id=submission.id,
    )
    db.commit()
    return submission
