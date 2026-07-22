from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import Submission, SubmissionPreview, VibesLedger, VibesReason
from app.services import submissions as submission_service
from app.services import vibes


def test_같은_request_key_이중_요청은_한_번만_생성하고_차감(db, make_user):
    requester = make_user(balance=3)
    request_key = uuid4()
    kwargs = {
        "requester": requester,
        "url": "https://example.com",
        "title": "멱등 요청",
        "description": "같은 폼이 두 번 도착해도 한 번만 처리됩니다.",
        "request_key": request_key,
    }

    first = submission_service.create_submission(db, **kwargs)
    second = submission_service.create_submission(db, **kwargs)

    db.refresh(requester)
    assert first.id == second.id
    assert requester.vibes_balance == 0
    assert db.scalar(select(func.count()).select_from(Submission)) == 1
    assert db.scalar(select(func.count()).select_from(SubmissionPreview)) == 1
    assert db.scalar(
        select(func.count())
        .select_from(VibesLedger)
        .where(VibesLedger.reason == VibesReason.submission_cost)
    ) == 1


@pytest.mark.parametrize(
    ("reason", "delta", "ref_id"),
    [
        (VibesReason.signup_bonus, 2, None),
        (VibesReason.signup_bonus, 3, 1),
        (VibesReason.submission_cost, -2, 1),
        (VibesReason.submission_cost, -3, None),
        (VibesReason.response_reward, 2, 1),
        (VibesReason.response_reward, 1, None),
        (VibesReason.submission_refund, 0, 1),
        (VibesReason.submission_refund, 4, 1),
        (VibesReason.submission_refund, 1, None),
    ],
)
def test_원장_reason별_delta와_ref_id_CHECK_위반은_DB가_거부(
    db, make_user, reason, delta, ref_id
):
    user = make_user(balance=0)
    db.add(
        VibesLedger(
            user_id=user.id,
            reason=reason,
            delta=delta,
            ref_id=ref_id,
        )
    )

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


@pytest.mark.parametrize(
    ("reason", "delta", "same_user"),
    [
        (VibesReason.signup_bonus, 3, True),
        (VibesReason.submission_cost, -3, False),
        (VibesReason.response_reward, 1, False),
        (VibesReason.submission_refund, 1, False),
    ],
)
def test_원장_reason별_멱등성_partial_unique_index가_중복을_거부(
    db, make_user, reason, delta, same_user
):
    first_user = make_user(balance=0)
    second_user = first_user if same_user else make_user(balance=0)
    ref_id = None if reason == VibesReason.signup_bonus else 9001
    db.add_all(
        [
            VibesLedger(
                user_id=first_user.id,
                reason=reason,
                delta=delta,
                ref_id=ref_id,
            ),
            VibesLedger(
                user_id=second_user.id,
                reason=reason,
                delta=delta,
                ref_id=ref_id,
            ),
        ]
    )

    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_가입_보너스_서비스는_재호출해도_한_건만_지급(db, make_user):
    user = make_user(balance=3)

    second = vibes.grant_signup_bonus(db, user)
    db.commit()

    db.refresh(user)
    assert second is None
    assert user.vibes_balance == 3
    assert db.scalar(
        select(func.count())
        .select_from(VibesLedger)
        .where(
            VibesLedger.user_id == user.id,
            VibesLedger.reason == VibesReason.signup_bonus,
        )
    ) == 1
