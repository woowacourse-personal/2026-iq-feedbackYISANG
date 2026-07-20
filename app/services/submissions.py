"""요청(Submission)/응답(Response) 도메인 로직."""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Response, Submission, SubmissionStatus, User, VibesReason
from app.services import vibes

MIN_ANSWER_1_LENGTH = 15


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


def why_cannot_respond(
    db: Session, *, submission: Submission, responder: User
) -> str | None:
    """응답 불가 사유를 돌려준다. 가능하면 None. (폼 노출용 사전 검사)"""
    if submission.requester_id == responder.id:
        return "본인 요청에는 응답할 수 없습니다."
    if submission.status == SubmissionStatus.completed:
        return "이미 응답이 마감된 요청입니다."
    duplicate = db.scalar(
        select(Response.id).where(
            Response.submission_id == submission.id,
            Response.responder_id == responder.id,
        )
    )
    if duplicate is not None:
        return "이미 이 요청에 응답했습니다."
    return None


def submit_response(
    db: Session,
    *,
    submission_id: int,
    responder: User,
    answer_1: str,
    score: int,
    reason_text: str,
    price_opinion: str | None,
) -> Response:
    """응답을 저장하고 Vibes 1을 적립하며 상태를 전환한다 (한 트랜잭션).

    동시 응답 경쟁(3건 초과)을 막기 위해 submission 행을 잠근 뒤 진행한다.
    """
    answer_1 = (answer_1 or "").strip()
    reason_text = (reason_text or "").strip()
    price_opinion = (price_opinion or "").strip() or None

    if len(re.sub(r"\s+", "", answer_1)) < MIN_ANSWER_1_LENGTH:
        raise SubmissionError(
            f"1번 문항 답변은 공백 제외 {MIN_ANSWER_1_LENGTH}자 이상 작성해야 합니다."
        )
    if not 1 <= score <= 5:
        raise SubmissionError("흥미 점수를 1~5 중에서 선택해주세요.")
    if not reason_text:
        raise SubmissionError("점수를 준 이유를 입력해주세요.")

    submission = db.execute(
        select(Submission).where(Submission.id == submission_id).with_for_update()
    ).scalar_one_or_none()
    if submission is None:
        raise SubmissionError("존재하지 않는 요청입니다.")

    blocked = why_cannot_respond(db, submission=submission, responder=responder)
    if blocked is not None:
        raise SubmissionError(blocked)

    response = Response(
        submission_id=submission.id,
        responder_id=responder.id,
        answer_1_understanding=answer_1,
        answer_2_interest_score=score,
        answer_2_reason=reason_text,
        answer_3_price_sensitivity=price_opinion,
    )
    db.add(response)
    db.flush()

    count = db.scalar(
        select(func.count())
        .select_from(Response)
        .where(Response.submission_id == submission.id)
    )
    if count >= submission.responses_needed:
        submission.status = SubmissionStatus.completed
    elif submission.status == SubmissionStatus.pending:
        submission.status = SubmissionStatus.collecting

    vibes.apply_delta(
        db,
        user_id=responder.id,
        delta=vibes.RESPONSE_REWARD,
        reason=VibesReason.response_reward,
        ref_id=response.id,
    )
    db.commit()
    return response
