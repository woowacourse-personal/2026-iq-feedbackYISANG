from app.config import Settings


def test_Railway_PostgreSQL_URL은_psycopg3_driver로_정규화한다():
    configured = Settings(
        _env_file=None,
        database_url=(
            "postgresql://vibecheck:secret@postgres.railway.internal:5432/vibecheck"
            "?sslmode=require"
        ),
    )

    assert configured.database_url == (
        "postgresql+psycopg://vibecheck:secret@postgres.railway.internal:5432/"
        "vibecheck?sslmode=require"
    )


def test_명시한_SQLAlchemy_driver는_변경하지_않는다():
    url = "postgresql+psycopg://vibecheck:secret@db.example.com/vibecheck"

    configured = Settings(_env_file=None, database_url=url)

    assert configured.database_url == url


def test_커스텀_Allowed_Hosts와_무관하게_Railway_필수_호스트를_허용한다():
    configured = Settings(
        _env_file=None,
        allowed_hosts="vibecheck.example.com,*.up.railway.app",
    )

    assert configured.allowed_host_list == [
        "vibecheck.example.com",
        "*.up.railway.app",
        "healthcheck.railway.app",
    ]

    required_only = Settings(_env_file=None, allowed_hosts="")
    assert required_only.allowed_host_list == [
        "healthcheck.railway.app",
        "*.up.railway.app",
    ]


def test_사이트_미리보기_캡처는_운영에서_켜고_필요하면_끌_수_있다(monkeypatch):
    monkeypatch.delenv("SITE_PREVIEW_CAPTURE_ENABLED", raising=False)
    assert Settings(_env_file=None).site_preview_capture_enabled is True
    assert (
        Settings(
            _env_file=None,
            site_preview_capture_enabled="false",
        ).site_preview_capture_enabled
        is False
    )
