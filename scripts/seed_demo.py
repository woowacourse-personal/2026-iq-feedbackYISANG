"""개발용 데모 데이터 시드.

두 번째 GitHub 계정 없이도 전체 흐름을 볼 수 있도록:
- 데모 유저 3명 생성 (가입 보너스 +3, 원장 경유)
- 기존 요청 중 응답이 부족한 것에 데모 응답을 채움 (검증·적립·상태 전환 모두 서비스 경유)
- 데모 유저 명의의 요청 2건 등록 (본인 계정으로 응답해볼 수 있게)

실행: .venv/bin/python -m scripts.seed_demo  (프로젝트 루트에서, dev DB 대상)
멱등: 이미 시드된 경우(github_id 900001 존재) 아무것도 하지 않는다.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Submission, SubmissionStatus, User
from app.services import submissions as submission_service
from app.services import review_attempts
from app.services import vibes

DEMO_USERS = [
    (900001, "kimcoder-demo"),
    (900002, "vibepark-demo"),
    (900003, "leetester-demo"),
]

DEMO_SUBMISSIONS = [
    {
        "url": "https://demo-taskflow.example.com",
        "title": "집중 타이머가 붙은 할 일 관리 앱 TaskFlow",
        "description": (
            "뽀모도로 타이머와 할 일 목록을 합친 웹앱입니다.\n"
            "첫 화면에서 타이머와 할 일의 관계가 직관적으로 보이는지 궁금합니다."
        ),
    },
    {
        "url": "https://demo-recipick.example.com",
        "title": "냉장고 재료로 레시피 추천해주는 레시픽",
        "description": (
            "가진 재료를 입력하면 만들 수 있는 요리를 추천해줍니다.\n"
            "재료 입력 과정이 귀찮게 느껴지지 않는지 봐주세요."
        ),
    },
]

DEMO_ANSWERS = [
    {
        "answer_1": "친구와 원격으로 같이 노래를 부를 수 있는 온라인 노래방 서비스로 이해했습니다. 마이크 없이 헤드셋만으로 된다는 점이 눈에 들어왔어요.",
        "score": 4,
        "reason_text": "컨셉이 신선하고 타깃(원거리 친구)이 명확해서 흥미로웠습니다. 다만 첫 화면에서 바로 체험할 수 있는 데모가 있으면 더 좋을 것 같아요.",
        "price_opinion": "친구들과 정기적으로 쓴다면 월 3,000원 정도는 낼 수 있을 것 같습니다.",
    },
    {
        "answer_1": "온라인으로 여러 명이 동시에 노래방처럼 노는 서비스 같습니다. 방을 만들어서 초대하는 구조로 보였습니다.",
        "score": 3,
        "reason_text": "재미있어 보이지만 혼자 들어왔을 때 뭘 해야 할지 살짝 막막했습니다. 첫 방문자용 가이드가 있으면 좋겠어요.",
        "price_opinion": None,
    },
    {
        "answer_1": "멀리 있는 친구와 함께 부르는 화상 노래방 서비스로 이해했습니다. 가사 싱크 화면이 인상적이었습니다.",
        "score": 5,
        "reason_text": "코로나 이후로 이런 서비스를 찾고 있었는데 바로 쓰고 싶습니다. 곡 검색도 빨랐어요.",
        "price_opinion": "무료면 매일 쓸 것 같고, 유료여도 월 5,000원까지는 괜찮습니다.",
    },
]


def main() -> None:
    db = SessionLocal()
    try:
        if db.scalar(select(User).where(User.github_id == DEMO_USERS[0][0])):
            print("이미 시드되어 있습니다. 건너뜁니다.")
            return

        demo_users = []
        for github_id, username in DEMO_USERS:
            user = User(github_id=github_id, github_username=username)
            db.add(user)
            db.flush()
            vibes.grant_signup_bonus(db, user)
            demo_users.append(user)
        db.commit()
        print(f"데모 유저 {len(demo_users)}명 생성")

        # 데모 요청 2건 (kimcoder, vibepark 명의 — 각자 가입 보너스 3으로 등록)
        for user, data in zip(demo_users[:2], DEMO_SUBMISSIONS):
            submission = submission_service.create_submission(
                db, requester=user, **data
            )
            print(f"데모 요청 등록: [{submission.id}] {submission.title}")

        # 응답이 부족한 (데모가 아닌) 기존 요청에 데모 응답을 채운다
        targets = db.scalars(
            select(Submission)
            .where(Submission.status != SubmissionStatus.completed)
            .where(Submission.requester_id.notin_([u.id for u in demo_users]))
            .order_by(Submission.created_at)
        ).all()
        for submission in targets:
            for user, answer in zip(demo_users, DEMO_ANSWERS):
                blocked = submission_service.why_cannot_respond(
                    db, submission=submission, responder=user
                )
                if blocked:
                    continue
                opened_at = datetime.now(UTC) - timedelta(minutes=1)
                attempt = review_attempts.get_or_create_attempt(
                    db,
                    submission_id=submission.id,
                    reviewer_id=user.id,
                    now=opened_at,
                )
                review_attempts.mark_target_opened(
                    db,
                    attempt_id=attempt.id,
                    submission_id=submission.id,
                    reviewer_id=user.id,
                    now=opened_at,
                )
                submission_service.submit_response(
                    db,
                    submission_id=submission.id,
                    responder=user,
                    review_attempt_id=attempt.id,
                    **answer,
                )
            db.refresh(submission)
            print(
                f"요청 [{submission.id}] '{submission.title}' → "
                f"status={submission.status.value}"
            )
    finally:
        db.close()


if __name__ == "__main__":
    main()
