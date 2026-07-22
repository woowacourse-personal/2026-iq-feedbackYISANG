import re
import struct
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def test_index_returns_200():
    client = TestClient(app)
    res = client.get("/")
    assert res.status_code == 200
    assert "FEEDBACK YISANG" in res.text
    assert "피드백, 그 이상." in res.text
    assert "만든 사람의<br>의도와," in res.text
    assert "문장으로 남깁니다.<br>" in res.text
    assert "피드백 3개로" in res.text
    assert 'aria-label="가입 보너스 날개 3개"' in res.text
    assert 'class="wing-mark"' in res.text
    assert "날개 3개" in res.text
    assert "WINGS" not in res.text
    assert "Vibes" not in res.text
    assert "INTENT · IMPRESSION · REVISION" not in res.text
    assert (
        'content="의식의 흐름으로 만든 서비스를 서로 써보고, '
        '피드백을 품앗이하는 곳."' in res.text
    )
    assert 'aria-label="FEEDBACK YISANG · 피드백 이상 홈"' in res.text
    assert 'href="/static/favicon-yisang.png?' in res.text
    assert 'src="/static/logo-yisang.png?' in res.text
    assert "og-feedback-yisang.png" in res.text
    assert '<meta name="theme-color" content="#f3f2ee">' in res.text
    versions = re.findall(
        r"/static/(?:favicon-yisang\.png|logo-yisang\.png|og-feedback-yisang\.png)\?v=(\d+)",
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

    social_card = client.get("/static/og-feedback-yisang.png")
    assert social_card.status_code == 200
    assert social_card.headers["content-type"] == "image/png"
    assert len(social_card.content) > 100_000
    assert social_card.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", social_card.content[16:24]) == (1200, 630)


def test_시각_시스템은_흑백과_빨강_포인트_및_모션_감소를_지원한다():
    css = Path("app/static/style.css").read_text()
    javascript = Path("app/static/app.js").read_text()

    assert "--signal: #d2261f" in css
    assert "--ink: #0c0c0c" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "IntersectionObserver" in javascript
    assert "prefers-reduced-motion: reduce" in javascript
    assert ".service-preview" in css
    assert "aspect-ratio: 16 / 9" in css
    assert "object-position: top center" in css

    for legacy_blue in ("#3155d9", "#2542b2", "#e1e6fa", "#8da0e8"):
        assert legacy_blue not in css.lower()
