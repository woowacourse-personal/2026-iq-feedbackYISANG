"""기한이 지난 피드백 요청을 만료하고 사용하지 않은 Wings를 돌려준다.

실행 예시::

    python -m scripts.expire_submissions --limit 100
"""

import argparse

from app.database import SessionLocal
from app.services.expiration import expire_due_submissions


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()

    with SessionLocal() as db:
        results = expire_due_submissions(db, limit=args.limit)

    refunded = sum(result.refund_amount for result in results)
    print(f"만료 {len(results)}건 처리, 날개 {refunded}개 반환")


if __name__ == "__main__":
    main()
