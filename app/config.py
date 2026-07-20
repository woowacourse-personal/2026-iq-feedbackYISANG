from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # development | production — 프로덕션에서는 안전장치가 강제된다
    environment: str = "development"

    database_url: str = "postgresql+psycopg://vibecheck:vibecheck@localhost:5433/vibecheck"
    session_secret: str = "dev-secret-change-me"

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    github_client_id: str = ""
    github_client_secret: str = ""
    github_oauth_redirect_uri: str = "http://localhost:8000/auth/github/callback"


settings = Settings()
