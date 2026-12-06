"""팝업스토어 기능 삭제(2026-12-06) 뒤에 남은 것이 없는지 본다.

네이버 블로그 검색 결과는 받은 그대로 보여 줘야 해서(특약) 엉뚱한 글을 걸러 낼 수 없었다. 그래서 기능을 통째로 지웠다.
지울 때 함께 옮긴 것: 둘러보기 검색의 큰 건물·번화가 좌표(app/explore.LANDMARKS)."""

from fastapi.testclient import TestClient

from app import explore
from app.config import ROOT
from app.main import app


def test_popup_api_and_assets_are_gone():
    with TestClient(app) as client:
        assert client.get("/api/popups", params={"region": "서울"}).status_code == 404
        assert client.get("/static/popups.js").status_code == 404
        assert client.get("/static/popups.css").status_code == 404
        assert "popups_enabled" not in client.get("/api/status").json()
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not [path for path in paths if "popup" in path]


def test_home_page_does_not_load_or_mention_popups():
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert "popups.js" not in html and "popups.css" not in html
    assert "팝업스토어" not in html
    assert not (ROOT / "app" / "popup_hubs.py").exists()


def test_landmark_coordinates_moved_into_explore():
    assert len(explore.LANDMARKS) == 35
    assert explore.center_for("서울", "더현대 서울")["name"] == "더현대 서울"
    center = explore.center_for("부산", "신세계 센텀시티")
    assert (center["lat"], center["lon"]) == (35.168818, 129.129523)
