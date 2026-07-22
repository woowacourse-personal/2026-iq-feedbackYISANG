import os
import re
from urllib.parse import urlsplit

# app 모듈이 임포트되기 전에 테스트 DB로 강제 전환한다.
# (pydantic-settings는 실제 환경변수를 .env보다 우선한다)
TEST_DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg://vibecheck:vibecheck@localhost:5433/vibecheck_test",
)
TEST_DATABASE_ADMIN_URL = os.environ.get(
    "TEST_DATABASE_ADMIN_URL",
    "postgresql://vibecheck:vibecheck@localhost:5433/vibecheck",
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("SITE_PREVIEW_CAPTURE_ENABLED", "false")

import psycopg
import pytest
from psycopg import sql

from app.database import Base, SessionLocal, engine
from app.models import User
from app.services import vibes


def _ensure_test_db() -> None:
    """테스트 DB가 없으면 만든다. docker compose의 Postgres가 떠 있어야 한다."""
    database_name = urlsplit(
        TEST_DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)
    ).path.lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_]+", database_name):
        raise RuntimeError("안전한 테스트 데이터베이스 이름이 아닙니다.")
    conn = psycopg.connect(TEST_DATABASE_ADMIN_URL, autocommit=True)
    try:
        conn.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
        )
    except psycopg.errors.DuplicateDatabase:
        pass
    finally:
        conn.close()


@pytest.fixture(scope="session", autouse=True)
def _tables():
    _ensure_test_db()
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.rollback()
    session.close()
    # 테스트 간 격리를 위해 모든 테이블을 비운다 (FK 순서 역순).
    with engine.begin() as conn:
        table_names = ", ".join(table.name for table in Base.metadata.sorted_tables)
        conn.exec_driver_sql(
            f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE"
        )


@pytest.fixture
def make_user(db):
    """지정한 잔액을 가진 유저를 만든다. 잔액도 원장을 통해서만 채운다."""
    counter = {"n": 0}

    def _make(balance: int = 3) -> User:
        if balance not in (0, vibes.SIGNUP_BONUS):
            raise ValueError(
                "테스트 사용자는 실제 가입 흐름과 같은 0 또는 가입 보너스 "
                f"{vibes.SIGNUP_BONUS} Wings만 지원합니다."
            )
        counter["n"] += 1
        user = User(
            github_id=1000 + counter["n"],
            github_username=f"tester{counter['n']}",
        )
        db.add(user)
        db.flush()
        if balance > 0:
            vibes.grant_signup_bonus(db, user)
        db.commit()
        return user

    return _make
