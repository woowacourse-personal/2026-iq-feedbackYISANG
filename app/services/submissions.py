"""요청(Submission)/응답(Response) 도메인 로직."""

import hashlib
import ipaddress
import re
import socket
import unicodedata
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Response, Submission, SubmissionStatus, User, VibesReason
from app.services import (
    expiration,
    reputation,
    review_attempts,
    submission_previews,
    vibes,
)

MIN_ANSWER_1_LENGTH = 30
MIN_ANSWER_2_REASON_LENGTH = 20
MAX_REWARDED_RESPONSES_PER_24H = 12
MAX_DESCRIPTION_LENGTH = 5_000
NEAR_DUPLICATE_LOOKBACK = 20
MIN_NEAR_DUPLICATE_LENGTH = 40


class SubmissionError(Exception):
    """요청/응답 규칙 위반. 메시지를 사용자에게 그대로 보여준다."""


def _normalize_for_fingerprint(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^\w]+", "", normalized, flags=re.UNICODE)


def response_content_fingerprint(answer_1: str, reason_text: str) -> str:
    """표현상 공백·문장부호만 바꾼 복사 답변도 같은 해시로 만든다."""
    canonical = normalized_response_content(answer_1, reason_text)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalized_response_content(answer_1: str, reason_text: str) -> str:
    return (
        f"{_normalize_for_fingerprint(answer_1)}\x1f"
        f"{_normalize_for_fingerprint(reason_text)}"
    )


def _edit_distance_within(left: str, right: str, max_distance: int) -> bool:
    """작은 편집 거리만 O(n * max_distance)로 판정한다."""
    if abs(len(left) - len(right)) > max_distance:
        return False
    if len(left) > len(right):
        left, right = right, left

    previous = {index: index for index in range(0, min(len(right), max_distance) + 1)}
    for left_index, left_character in enumerate(left, start=1):
        start = max(0, left_index - max_distance)
        end = min(len(right), left_index + max_distance)
        current: dict[int, int] = {}
        if start == 0:
            current[0] = left_index
        for right_index in range(max(1, start), end + 1):
            deletion = previous.get(right_index, max_distance + 1) + 1
            insertion = current.get(right_index - 1, max_distance + 1) + 1
            substitution = previous.get(right_index - 1, max_distance + 1) + (
                left_character != right[right_index - 1]
            )
            current[right_index] = min(deletion, insertion, substitution)
        if not current or min(current.values()) > max_distance:
            return False
        previous = current
    return previous.get(len(right), max_distance + 1) <= max_distance


def responses_are_near_duplicate(
    answer_1: str,
    reason_text: str,
    previous_answer_1: str,
    previous_reason_text: str,
) -> bool:
    """긴 답변에서 글자 몇 개만 바꾼 보상 파밍 템플릿을 보수적으로 탐지한다."""
    current = normalized_response_content(answer_1, reason_text)
    previous = normalized_response_content(previous_answer_1, previous_reason_text)
    shorter = min(len(current), len(previous))
    if shorter < MIN_NEAR_DUPLICATE_LENGTH:
        return False
    # 일반적인 길이의 답변은 2글자, 긴 답변도 최대 12글자(3%)까지만
    # 동일 템플릿으로 본다. 주제와 근거가 실제로 달라진 답변은 통과시킨다.
    max_distance = max(2, min(12, round(max(len(current), len(previous)) * 0.03)))
    return _edit_distance_within(current, previous, max_distance)


def _validate_public_https_url(url: str) -> None:
    """브라우저가 내부 주소나 자격 증명 포함 URL로 이동하지 않게 막는다."""
    if any(ord(character) < 32 or ord(character) == 127 for character in url):
        raise SubmissionError("URL에 제어 문자를 사용할 수 없습니다.")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        # 잘못된 포트(예: :abc, 65536 초과)는 속성 접근 시 ValueError가 난다.
        parsed.port
    except ValueError as exc:
        raise SubmissionError("올바른 HTTPS URL을 입력해주세요.") from exc

    if parsed.scheme.lower() != "https":
        raise SubmissionError("안전한 서비스 확인을 위해 HTTPS URL만 등록할 수 있습니다.")
    if parsed.port not in (None, 443):
        raise SubmissionError("표준 HTTPS 포트(443)를 사용하는 URL만 등록할 수 있습니다.")
    if parsed.username is not None or parsed.password is not None:
        raise SubmissionError("사용자 정보가 포함된 URL은 등록할 수 없습니다.")
    if not hostname:
        raise SubmissionError("호스트가 있는 올바른 HTTPS URL을 입력해주세요.")

    hostname = hostname.rstrip(".").lower()
    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise SubmissionError("로컬 또는 내부 네트워크 주소는 등록할 수 없습니다.")

    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        # OS resolver는 127.1, 0x7f000001 같은 비표준 표기를 사설 IPv4로
        # 해석할 수 있다. 브라우저와 캡처 제공자에 넘기기 전에 모두 거부한다.
        try:
            socket.inet_aton(hostname)
        except OSError:
            pass
        else:
            raise SubmissionError("표준 형식이 아닌 IP 주소는 등록할 수 없습니다.")
        if "." not in hostname:
            raise SubmissionError("공개 도메인이 있는 HTTPS URL을 입력해주세요.")
    else:
        if not ip.is_global:
            raise SubmissionError("공개 인터넷 IP 주소만 등록할 수 있습니다.")


def create_submission(
    db: Session,
    *,
    requester: User,
    url: str,
    title: str,
    description: str,
    request_key: UUID | str | None = None,
) -> Submission:
    """요청을 생성하고 Wings 3개를 차감한다 (한 트랜잭션).

    잔액이 부족하면 InsufficientVibesError가 올라오며,
    호출자는 예외 시 rollback해야 한다.
    """
    if request_key is None:
        parsed_request_key = uuid4()
    else:
        try:
            parsed_request_key = (
                request_key if isinstance(request_key, UUID) else UUID(request_key)
            )
        except (TypeError, ValueError) as exc:
            raise SubmissionError("잘못된 요청 식별자입니다. 폼을 새로고침해주세요.") from exc

    # 같은 사용자의 이중 POST를 직렬화한다. 이미 같은 request_key로 생성된
    # 요청이면 기존 결과를 반환해 Submission과 -3 원장을 다시 만들지 않는다.
    db.execute(
        select(User)
        .where(User.id == requester.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).scalar_one()
    existing = db.scalar(
        select(Submission).where(Submission.request_key == parsed_request_key)
    )
    if existing is not None:
        if existing.requester_id != requester.id:
            raise SubmissionError("잘못된 요청 식별자입니다. 폼을 새로고침해주세요.")
        submission_previews.ensure_preview_row(db, submission=existing)
        db.commit()
        return existing

    url = (url or "").strip()
    title = (title or "").strip()
    description = (description or "").strip()

    if len(url) > 2048:
        raise SubmissionError("URL이 너무 깁니다 (최대 2048자).")
    _validate_public_https_url(url)
    if not title:
        raise SubmissionError("제목을 입력해주세요.")
    if len(title) > 255:
        raise SubmissionError("제목이 너무 깁니다 (최대 255자).")
    if not description:
        raise SubmissionError("설명을 입력해주세요.")
    if len(description) > MAX_DESCRIPTION_LENGTH:
        raise SubmissionError(
            f"설명이 너무 깁니다 (최대 {MAX_DESCRIPTION_LENGTH:,}자)."
        )

    reputation_block = reputation.submission_block_reason(
        db, user_id=requester.id
    )
    if reputation_block is not None:
        raise SubmissionError(reputation_block)

    submission = Submission(
        requester_id=requester.id,
        request_key=parsed_request_key,
        url=url,
        title=title,
        description=description,
    )
    db.add(submission)
    db.flush()
    submission_previews.ensure_preview_row(db, submission=submission)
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
    if submission.status == SubmissionStatus.expired:
        return "응답 기한이 지나 만료된 요청입니다."
    if submission.status == SubmissionStatus.cancelled:
        return "요청자가 취소한 요청입니다."
    if submission.expires_at <= datetime.now(UTC):
        return "응답 기한이 지나 만료된 요청입니다."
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
    review_attempt_id: UUID | str,
    now: datetime | None = None,
) -> Response:
    """응답을 저장하고 Wing 1개를 적립하며 상태를 전환한다 (한 트랜잭션).

    동시 응답 경쟁(3건 초과)을 막기 위해 submission 행을 잠근 뒤 진행한다.
    """
    checked_at = now or datetime.now(UTC)
    answer_1 = (answer_1 or "").strip()
    reason_text = (reason_text or "").strip()
    price_opinion = (price_opinion or "").strip() or None

    if len(re.sub(r"\s+", "", answer_1)) < MIN_ANSWER_1_LENGTH:
        raise SubmissionError(
            f"1번 문항 답변은 공백 제외 {MIN_ANSWER_1_LENGTH}자 이상 작성해야 합니다."
        )
    if not 1 <= score <= 5:
        raise SubmissionError("흥미 점수를 1~5 중에서 선택해주세요.")
    if len(re.sub(r"\s+", "", reason_text)) < MIN_ANSWER_2_REASON_LENGTH:
        raise SubmissionError(
            f"2번 문항의 이유는 공백 제외 {MIN_ANSWER_2_REASON_LENGTH}자 이상 "
            "작성해야 합니다."
        )

    content_fingerprint = response_content_fingerprint(answer_1, reason_text)

    submission = db.execute(
        select(Submission).where(Submission.id == submission_id).with_for_update()
    ).scalar_one_or_none()
    if submission is None:
        raise SubmissionError("존재하지 않는 요청입니다.")

    expiration_result = expiration.expire_locked_submission(
        db, submission=submission, now=checked_at
    )
    if expiration_result.changed:
        # 만료 상태와 부분 환불은 응답 실패와 별개로 확정되어야 한다.
        db.commit()
        raise SubmissionError("응답 기한이 지나 만료된 요청입니다.")

    blocked = why_cannot_respond(db, submission=submission, responder=responder)
    if blocked is not None:
        raise SubmissionError(blocked)

    try:
        review_attempt = review_attempts.lock_attempt(
            db,
            attempt_id=review_attempt_id,
            submission_id=submission.id,
            reviewer_id=responder.id,
        )
        review_attempts.validate_ready(review_attempt, now=checked_at)
    except review_attempts.ReviewAttemptError as exc:
        raise SubmissionError(str(exc)) from exc

    # 같은 리뷰어의 서로 다른 요청 동시 제출도 직렬화해 복사 답변 검사와
    # 보상 원장 기록을 한 흐름으로 보호한다.
    db.execute(
        select(User)
        .where(User.id == responder.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).scalar_one()
    rewarded_in_window = db.scalar(
        select(func.count())
        .select_from(Response)
        .where(
            Response.responder_id == responder.id,
            Response.created_at >= checked_at - timedelta(hours=24),
        )
    )
    if rewarded_in_window >= MAX_REWARDED_RESPONSES_PER_24H:
        raise SubmissionError(
            "24시간 동안 받을 수 있는 응답 보상 한도에 도달했습니다. "
            "잠시 쉬었다가 다시 참여해주세요."
        )
    copied = db.scalar(
        select(Response.id).where(
            Response.responder_id == responder.id,
            Response.content_fingerprint == content_fingerprint,
        )
    )
    if copied is not None:
        raise SubmissionError(
            "이전에 제출한 답변과 내용이 같습니다. 서비스에 맞는 구체적인 "
            "피드백으로 작성해주세요."
        )
    recent_responses = db.scalars(
        select(Response)
        .where(Response.responder_id == responder.id)
        .order_by(Response.created_at.desc(), Response.id.desc())
        .limit(NEAR_DUPLICATE_LOOKBACK)
    ).all()
    if any(
        responses_are_near_duplicate(
            answer_1,
            reason_text,
            previous.answer_1_understanding,
            previous.answer_2_reason,
        )
        for previous in recent_responses
    ):
        raise SubmissionError(
            "이전 답변에서 글자 몇 개만 바꾼 내용으로 보여요. 이 서비스에서 "
            "직접 확인한 화면과 행동을 새롭게 작성해주세요."
        )

    response = Response(
        submission_id=submission.id,
        responder_id=responder.id,
        answer_1_understanding=answer_1,
        answer_2_interest_score=score,
        answer_2_reason=reason_text,
        answer_3_price_sensitivity=price_opinion,
        content_fingerprint=content_fingerprint,
    )
    db.add(response)
    db.flush()
    review_attempt.submitted_response_id = response.id

    count = db.scalar(
        select(func.count())
        .select_from(Response)
        .where(Response.submission_id == submission.id)
    )
    if count >= submission.responses_needed:
        submission.status = SubmissionStatus.completed
        submission.closed_at = checked_at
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
