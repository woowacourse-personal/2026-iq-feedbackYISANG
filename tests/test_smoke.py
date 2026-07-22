import mimetypes
import re
import struct
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app


def test_index_returns_200():
    client = TestClient(app)
    res = client.get("/")
    assert res.status_code == 200
    assert "FEEDBACK YISANG" in res.text
    assert "피드백, 그 이상." in res.text
    assert "만든 서비스를<br>낯선 시선에 건네보세요." in res.text
    assert (
        "의식의 흐름으로 만든 서비스도 괜찮아요.<br>"
        "서로 직접 써보고,<br>다음 수정을 위한 문장을 나눕니다."
        in res.text
    )
    assert 'class="home-brand-name">FEEDBACK YISANG</span>' in res.text
    assert res.text.count("만든 서비스를<br>낯선 시선에 건네보세요.") == 1
    assert "첫인상 3개" not in res.text
    assert 'aria-label="요청 비용 날개 3개"' in res.text
    assert 'aria-label="보상 날개 1개"' in res.text
    assert 'class="wing-mark"' in res.text
    assert "WINGS" not in res.text
    assert "Vibes" not in res.text
    assert "INTENT · IMPRESSION · REVISION" not in res.text
    assert res.text.count("<h1") == 1
    assert (
        'content="의식의 흐름으로 만든 서비스를 서로 써보고, '
        '피드백을 품앗이하는 곳."' in res.text
    )
    assert 'aria-label="FEEDBACK YISANG · 피드백 이상 홈"' in res.text
    assert 'href="/static/favicon-yisang.png?' in res.text
    assert 'src="/static/logo-yisang.png?' in res.text
    assert "og-feedback-yisang-v2.png" in res.text
    assert 'class="home-hero__art-image"' in res.text
    assert 'srcset="/static/hero-feedback-yisang-ink-wings-portrait.webp?' in res.text
    assert 'src="/static/hero-feedback-yisang-ink-wings-portrait.png?' in res.text
    assert 'fetchpriority="high"' in res.text
    assert '<meta name="theme-color" content="#f7f7f5">' in res.text
    versions = re.findall(
        r"/static/(?:favicon-yisang\.png|logo-yisang\.png|og-feedback-yisang-v2\.png|hero-feedback-yisang-ink-wings-portrait\.(?:png|webp))\?v=(\d+)",
        res.text,
    )
    assert versions and all(version != "0" for version in versions)
    assert len(set(versions)) == 1

    favicon = client.get("/static/favicon-yisang.png")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"] == "image/png"
    assert struct.unpack(">II", favicon.content[16:24]) == (64, 64)

    logo = client.get("/static/logo-yisang.png")
    assert logo.status_code == 200
    assert logo.headers["content-type"] == "image/png"
    assert struct.unpack(">II", logo.content[16:24]) == (512, 512)

    social_card = client.get("/static/og-feedback-yisang-v2.png")
    assert social_card.status_code == 200
    assert social_card.headers["content-type"] == "image/png"
    assert len(social_card.content) > 100_000
    assert social_card.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", social_card.content[16:24]) == (1731, 909)

    hero_art = client.get("/static/hero-feedback-yisang-ink-wings-portrait.webp")
    assert hero_art.status_code == 200
    assert hero_art.headers["content-type"] == "image/webp"
    assert hero_art.content.startswith(b"RIFF")
    with Image.open(BytesIO(hero_art.content)) as image:
        assert image.format == "WEBP"
        assert image.size == (751, 909)
    assert mimetypes.guess_type("hero-feedback-yisang-ink-wings-portrait.webp")[0] == "image/webp"


def test_시각_시스템은_먹빛_남청과_여백_및_모션_감소를_지원한다():
    css = Path("app/static/style.css").read_text()
    javascript = Path("app/static/app.js").read_text()

    assert "--signal: #46516c" in css
    assert "--ink: #191a1d" in css
    assert "--text-muted: #626a75" in css
    assert "--control-border: #89929d" in css
    assert "--red: #b4473e" in css
    assert "--signal: #d2261f" not in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "IntersectionObserver" in javascript
    assert "prefers-reduced-motion: reduce" in javascript
    assert ".home-hero__inner" in css
    assert ".home-hero__art-image" in css
    assert ".home-hero__art-portrait" in css
    assert ".home-hero__art-portrait::after" in css
    assert ".home-brand-name" in css
    assert ".home-brand-message" in css
    assert "align-self: stretch" in css
    assert ".home-showcase" not in css
    assert "min-height: clamp(580px" in css
    assert "grid-template-columns: repeat(3" in css
    assert "body::before { display: none; }" in css
    assert ".service-preview__fallback::before { display: none; }" in css
    assert ".service-preview" in css
    assert "aspect-ratio: 16 / 9" in css
    assert "object-position: top center" in css
    assert ".profile-page { max-width: 820px; }" in css
    assert ".account-quality" in css

    for legacy_blue in ("#3155d9", "#2542b2", "#e1e6fa", "#8da0e8"):
        assert legacy_blue not in css.lower()


def test_작업_페이지는_반복적인_분할색_제목을_쓰지_않는다():
    template_names = ("me.html", "profile.html", "submissions/new.html", "submissions/respond.html", "submissions/result.html")

    for template_name in template_names:
        html = (Path("app/templates") / template_name).read_text()
        assert '<header class="page-heading">' in html
        assert "<br><span>" not in html
        assert 'class="page-kicker"' in html
