"""유실되거나 재시도 시각이 된 사이트 미리보기를 제한된 수만 처리한다.

실행 예시::

    python -m scripts.capture_submission_previews --limit 20
"""

import argparse

from app.services.submission_previews import process_due_previews


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    attempted, succeeded = process_due_previews(limit=args.limit)
    print(f"미리보기 {attempted}건 시도, {succeeded}건 저장")


if __name__ == "__main__":
    main()
