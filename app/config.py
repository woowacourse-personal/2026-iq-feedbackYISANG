from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_REQUIRED_RAILWAY_HOSTS = ("healthcheck.railway.app", "*.up.railway.app")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    environment: Literal["development", "test", "staging", "production"] = (
        "development"
    )

    database_url: str = "postgresql+psycopg://vibecheck:vibecheck@localhost:5433/vibecheck"
    session_secret: str = "dev-secret-change-me"

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_driver(cls, value: object) -> object:
        """Railway 기본 PostgreSQL URL을 설치된 psycopg3 드라이버로 맞춘다.

        접두사만 정확히 바꿔 비밀번호나 query string 안의 텍스트는 건드리지
        않는다. 이미 명시적인 SQLAlchemy driver가 있으면 그대로 둔다.
        """
        if isinstance(value, str) and value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    # 콤마 구분. Railway 기본 도메인과 로컬/테스트 호스트만 기본 허용하고,
    # 커스텀 도메인은 운영 환경변수 ALLOWED_HOSTS로 명시한다.
    allowed_hosts: str = (
        "localhost,127.0.0.1,testserver,healthcheck.railway.app,*.up.railway.app"
    )
    max_request_body_bytes: int = 64 * 1024
    git_sha: str = ""
    railway_git_commit_sha: str = ""
    # 먼저 평가/점수만 수집하는 shadow mode로 배포한다. 데이터 검토 후 활성화한다.
    reputation_enforcement_enabled: bool = False
    # 테스트/비상 운영에서는 캡처만 끌 수 있다. 요청 등록과 기존 이미지는 유지된다.
    site_preview_capture_enabled: bool = True

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_deployed(self) -> bool:
        return self.environment in ("staging", "production")

    @property
    def deployment_sha(self) -> str:
        return self.git_sha or self.railway_git_commit_sha or "unknown"

    @property
    def allowed_host_list(self) -> list[str]:
        configured_hosts = [
            host.strip() for host in self.allowed_hosts.split(",") if host.strip()
        ]
        # ALLOWED_HOSTS를 커스텀 도메인만으로 덮어써도 Railway readiness probe와
        # 기본 배포 도메인은 TrustedHostMiddleware를 통과해야 한다.
        return list(dict.fromkeys((*configured_hosts, *_REQUIRED_RAILWAY_HOSTS)))

    github_client_id: str = ""
    github_client_secret: str = ""
    github_oauth_redirect_uri: str = "http://localhost:8000/auth/github/callback"


settings = Settings()
