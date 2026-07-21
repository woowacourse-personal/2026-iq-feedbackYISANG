from fastapi.testclient import TestClient

from app.main import app


def test_index_returns_200():
    client = TestClient(app)
    res = client.get("/")
    assert res.status_code == 200
    assert "바이브 포레스트" in res.text
    assert 'href="/static/favicon.svg?' in res.text
    assert "og-vibe-forest.png" in res.text

    favicon = client.get("/static/favicon.svg")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")

    social_card = client.get("/static/og-vibe-forest.png")
    assert social_card.status_code == 200
    assert social_card.headers["content-type"] == "image/png"
    assert len(social_card.content) > 100_000
